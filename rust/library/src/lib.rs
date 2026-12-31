//! Hiredra's library and its search (#88, #89).
//!
//! The library is a folder of tab-separated files, one per kind (`roles.tsv`, `places.tsv`, ...). Every file has
//! the columns `name`, `group` and `count`: a role's field, a place's country, a word's kind; `count` is how often
//! the jobs in the database use it, and it orders the results. `related.tsv` is the one exception: `name`, `other`,
//! `score` (how alike two roles are, by the skills their jobs ask for).
//!
//! Two kinds of search:
//! - [`Index::search`] is the search box as the user types: names that start with the text, then names with a word
//!   that starts with it; when nothing matches as typed, names one or two typos away. It reads one compact index (an `fst` set); typos are
//!   matched with tantivy's Levenshtein automata.
//! - [`Scanner::scan`] finds every listed word or phrase inside a text (a job, a résumé line) in one pass
//!   (Aho-Corasick), counting a match only on whole words.

pub mod skilltag;
pub mod titles;
pub mod words;

use std::collections::{HashMap, HashSet};
use std::fs;
use std::io;
use std::path::Path;

use aho_corasick::{AhoCorasick, AhoCorasickKind, MatchKind};
use fst::automaton::{Automaton, Str};
use fst::{IntoStreamer, Set, Streamer};
use levenshtein_automata::{DFA, Distance, LevenshteinAutomatonBuilder, SINK_STATE};
use std::sync::OnceLock;

/// A typo matcher for one query: matches every key that starts with something within its distance of the query
/// (a swapped pair of letters counts as one typo). Built from a table made once per distance, so a query costs
/// microseconds (tantivy's `levenshtein_automata`).
struct Typos(DFA);

impl Automaton for Typos {
    type State = u32;
    fn start(&self) -> u32 {
        self.0.initial_state()
    }
    fn is_match(&self, s: &u32) -> bool {
        matches!(self.0.distance(*s), Distance::Exact(_))
    }
    fn can_match(&self, s: &u32) -> bool {
        *s != SINK_STATE
    }
    fn accept(&self, s: &u32, byte: u8) -> u32 {
        self.0.transition(*s, byte)
    }
}

fn typo_tables() -> &'static [LevenshteinAutomatonBuilder; 2] {
    static T: OnceLock<[LevenshteinAutomatonBuilder; 2]> = OnceLock::new();
    T.get_or_init(|| {
        [
            LevenshteinAutomatonBuilder::new(1, true),
            LevenshteinAutomatonBuilder::new(2, true),
        ]
    })
}

/// One line of a library file.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub name: String,
    pub group: String,
    pub count: u64,
    /// Other spellings that find this entry too ("ML Engineer", "Bangalore").
    pub aliases: Vec<String>,
}

/// How a search result matched, best first.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
#[repr(u8)]
pub enum Match {
    /// The name starts with the text.
    Start,
    /// A later word of the name starts with the text.
    Word,
    /// The name starts with something one or two typos away from the text.
    Typo,
}

/// Lowercase, letters and digits kept (with `+`, `#` and `.` for names like C++, C# and .NET), every other run of
/// characters one space. The same rule builds the index and reads the query, so they always agree.
pub fn normalize(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut space = false;
    for ch in text.chars().flat_map(char::to_lowercase) {
        if ch.is_alphanumeric() || matches!(ch, '+' | '#' | '.') {
            if space && !out.is_empty() {
                out.push(' ');
            }
            space = false;
            out.push(ch);
        } else {
            space = true;
        }
    }
    out
}

/// The search-box index over one kind of entry.
pub struct Index {
    entries: Vec<Entry>,
    keys: Set<Vec<u8>>,
    /// The best results for every text of 1 to 3 characters, worked out when the index loads: such a short text
    /// can match tens of thousands of spellings, and the answer never changes.
    short: HashMap<String, Vec<(u32, Match)>>,
}

/// How many results are kept for each short text; a search asking for more goes the long way.
const SHORT_KEEP: usize = 50;

// A key is the normalized name from one word onwards, then a 0 byte, then 0 (first word) or 1 (a later word), then
// the entry's number in 4 bytes. Keeping the number inside the key lets one sorted set hold every word start.
const SEP: u8 = 0;

fn decode(key: &[u8]) -> (bool, usize) {
    let n = key.len();
    let id = u32::from_be_bytes([key[n - 4], key[n - 3], key[n - 2], key[n - 1]]) as usize;
    (key[n - 5] == 0, id)
}

impl Index {
    pub fn new(entries: Vec<Entry>) -> Self {
        let mut keys: Vec<Vec<u8>> = Vec::with_capacity(entries.len() * 3);
        for (id, e) in entries.iter().enumerate() {
            for spelling in std::iter::once(&e.name).chain(&e.aliases) {
                let norm = normalize(spelling);
                let starts = std::iter::once(0).chain(norm.match_indices(' ').map(|(i, _)| i + 1));
                for (n, at) in starts.enumerate() {
                    let mut k = norm.as_bytes()[at..].to_vec();
                    k.push(SEP);
                    k.push(u8::from(n > 0));
                    k.extend_from_slice(&(id as u32).to_be_bytes());
                    keys.push(k);
                }
            }
        }
        keys.sort_unstable();
        keys.dedup();
        let mut short: HashMap<String, Vec<(u32, Match)>> = HashMap::new();
        for k in &keys {
            let (first, id) = decode(k);
            let m = if first { Match::Start } else { Match::Word };
            let text = std::str::from_utf8(&k[..k.len() - 6]).unwrap_or("");
            for (i, ch) in text.char_indices().take(3) {
                short
                    .entry(text[..i + ch.len_utf8()].to_owned())
                    .or_default()
                    .push((id as u32, m));
            }
        }
        let rank = |e: &[Entry], &(id, m): &(u32, Match)| {
            (
                m,
                std::cmp::Reverse(e[id as usize].count),
                e[id as usize].name.len(),
                id,
            )
        };
        for v in short.values_mut() {
            v.sort_unstable_by_key(|x| rank(&entries, x));
            let mut seen = HashSet::new();
            v.retain(|x| seen.insert(x.0));
            v.truncate(SHORT_KEEP);
        }
        let keys = Set::from_iter(keys).expect("sorted, unique keys");
        Index {
            entries,
            keys,
            short,
        }
    }

    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }

    /// The best `limit` names for what the user has typed: by how they matched, then by how common they are.
    pub fn search(&self, query: &str, limit: usize) -> Vec<(&Entry, Match)> {
        let q = normalize(query);
        if q.is_empty() || limit == 0 {
            return Vec::new();
        }
        if limit <= SHORT_KEEP
            && q.chars().count() <= 3
            && let Some(v) = self.short.get(&q)
        {
            return v
                .iter()
                .take(limit)
                .map(|&(id, m)| (&self.entries[id as usize], m))
                .collect();
        }
        // The best match per entry, in a plain array: far cheaper than a hash map when a short query hits thousands.
        let mut best: Vec<u8> = vec![u8::MAX; self.entries.len()];
        let mut hit: Vec<u32> = Vec::new();
        fn keep(best: &mut [u8], hit: &mut Vec<u32>, key: &[u8], typo: bool) {
            let (first, id) = decode(key);
            let m = if typo {
                Match::Typo
            } else if first {
                Match::Start
            } else {
                Match::Word
            } as u8;
            if best[id] == u8::MAX {
                hit.push(id as u32);
            }
            best[id] = best[id].min(m);
        }
        let mut s = self.keys.search(Str::new(&q).starts_with()).into_stream();
        while let Some(k) = s.next() {
            keep(&mut best, &mut hit, k, false);
        }
        // Typos only when nothing matched as typed ("did you mean"), and only on queries long enough to mean
        // something: one typo from 4 letters, two from 8.
        let chars = q.chars().count();
        if hit.is_empty() && chars >= 4 {
            let table = &typo_tables()[usize::from(chars >= 8)];
            let mut s = self
                .keys
                .search(Typos(table.build_prefix_dfa(&q)))
                .into_stream();
            while let Some(k) = s.next() {
                keep(&mut best, &mut hit, k, true);
            }
        }
        let tier = |b: u8| match b {
            0 => Match::Start,
            1 => Match::Word,
            _ => Match::Typo,
        };
        let mut found: Vec<(usize, Match)> = hit
            .into_iter()
            .map(|id| (id as usize, tier(best[id as usize])))
            .collect();
        let rank = |&(id, m): &(usize, Match)| {
            let e = &self.entries[id];
            (m, std::cmp::Reverse(e.count), e.name.len(), id)
        };
        if found.len() > limit {
            found.select_nth_unstable_by_key(limit - 1, rank);
            found.truncate(limit);
        }
        found.sort_unstable_by_key(rank);
        found
            .into_iter()
            .map(|(id, m)| (&self.entries[id], m))
            .collect()
    }
}

/// Finds listed words and phrases inside a text.
pub struct Scanner {
    entries: Vec<Entry>,
    ac: AhoCorasick,
}

fn word_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b >= 0x80
}

impl Scanner {
    pub fn new(entries: Vec<Entry>) -> Self {
        let patterns: Vec<String> = entries.iter().map(|e| e.name.to_lowercase()).collect();
        let ac = AhoCorasick::builder()
            .ascii_case_insensitive(true)
            .match_kind(MatchKind::LeftmostLongest)
            .kind(Some(AhoCorasickKind::DFA))
            .build(&patterns)
            .expect("patterns build");
        Scanner { entries, ac }
    }

    /// Every entry found in `text` on whole words, each once, in the order first seen.
    pub fn scan(&self, text: &str) -> Vec<&Entry> {
        let bytes = text.as_bytes();
        let mut seen = vec![false; self.entries.len()];
        let mut out = Vec::new();
        for m in self.ac.find_iter(text) {
            let before = m.start() > 0 && word_char(bytes[m.start() - 1]);
            let after = m.end() < bytes.len() && word_char(bytes[m.end()]);
            let id = m.pattern().as_usize();
            if !before && !after && !seen[id] {
                seen[id] = true;
                out.push(&self.entries[id]);
            }
        }
        out
    }
}

/// Every file of one library folder.
pub struct Library {
    pub indexes: HashMap<String, Index>,
    pub scanners: HashMap<String, Scanner>,
    pub related: HashMap<String, Vec<(String, f32)>>,
}

/// The kinds that are looked for inside texts; every other kind is searched as the user types.
pub const SCANNED: [&str; 3] = ["levels", "phrases", "wording"];
/// Scanned kinds the search box can search as well: the Résumé page adds a library word to avoid (#93).
pub const SEARCHED_TOO: [&str; 1] = ["wording"];

fn read_tsv(path: &Path) -> io::Result<Vec<Vec<String>>> {
    let text = fs::read_to_string(path)?;
    Ok(text
        .lines()
        .skip(1)
        .filter(|l| !l.trim().is_empty())
        .map(|l| l.split('\t').map(str::to_owned).collect())
        .collect())
}

fn bad(path: &Path, line: usize, why: &str) -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        format!("{}, line {}: {why}", path.display(), line + 2),
    )
}

impl Library {
    pub fn load(dir: &Path) -> io::Result<Self> {
        let mut lib = Library {
            indexes: HashMap::new(),
            scanners: HashMap::new(),
            related: HashMap::new(),
        };
        let mut paths: Vec<_> = fs::read_dir(dir)?
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().is_some_and(|x| x == "tsv"))
            .collect();
        paths.sort();
        for path in paths {
            let kind = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or_default()
                .to_owned();
            let rows = read_tsv(&path)?;
            if kind == "related" {
                for (i, r) in rows.iter().enumerate() {
                    let [a, b, s] = &r[..] else {
                        return Err(bad(&path, i, "needs name, other and score"));
                    };
                    let s: f32 = s
                        .parse()
                        .map_err(|_| bad(&path, i, "score is not a number"))?;
                    lib.related
                        .entry(a.clone())
                        .or_default()
                        .push((b.clone(), s));
                }
                for v in lib.related.values_mut() {
                    v.sort_by(|x, y| y.1.total_cmp(&x.1));
                }
                continue;
            }
            let mut entries = Vec::with_capacity(rows.len());
            for (i, r) in rows.iter().enumerate() {
                let [name, group, count, rest @ ..] = &r[..] else {
                    return Err(bad(&path, i, "needs name, group and count"));
                };
                let count = count
                    .parse()
                    .map_err(|_| bad(&path, i, "count is not a whole number"))?;
                let aliases = rest
                    .first()
                    .map(|a| {
                        a.split('|')
                            .filter(|s| !s.is_empty())
                            .map(str::to_owned)
                            .collect()
                    })
                    .unwrap_or_default();
                entries.push(Entry {
                    name: name.clone(),
                    group: group.clone(),
                    count,
                    aliases,
                });
            }
            if SEARCHED_TOO.contains(&kind.as_str()) {
                lib.indexes
                    .insert(kind.clone(), Index::new(entries.clone()));
            }
            if SCANNED.contains(&kind.as_str()) {
                lib.scanners.insert(kind, Scanner::new(entries));
            } else {
                lib.indexes.insert(kind, Index::new(entries));
            }
        }
        Ok(lib)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn e(name: &str, group: &str, count: u64) -> Entry {
        Entry {
            name: name.into(),
            group: group.into(),
            count,
            aliases: Vec::new(),
        }
    }

    fn roles() -> Index {
        Index::new(vec![
            e("AI Engineer", "agent_llm", 2118),
            e("Machine Learning Engineer", "ml", 1483),
            e("Applied AI Engineer", "agent_llm", 300),
            e("Backend Engineer", "backend", 1344),
            e("Full Stack Developer", "generic_swe", 664),
            e("C++ Developer", "backend", 90),
        ])
    }

    fn names<'a>(r: &[(&'a Entry, Match)]) -> Vec<&'a str> {
        r.iter().map(|(e, _)| e.name.as_str()).collect()
    }

    #[test]
    fn normalize_keeps_tech_names() {
        assert_eq!(
            normalize("  Sr. C++ / C# Dev (.NET) "),
            "sr. c++ c# dev .net"
        );
    }

    #[test]
    fn start_beats_word_and_count_orders_each() {
        let idx = roles();
        let r = idx.search("ai", 10);
        assert_eq!(names(&r), ["AI Engineer", "Applied AI Engineer"]);
        assert_eq!(r[0].1, Match::Start);
        assert_eq!(r[1].1, Match::Word);
    }

    #[test]
    fn a_later_word_is_found() {
        assert_eq!(
            names(&roles().search("learn", 5)),
            ["Machine Learning Engineer"]
        );
        assert_eq!(
            names(&roles().search("eng", 2)),
            ["AI Engineer", "Machine Learning Engineer"]
        );
    }

    #[test]
    fn typos_are_found_only_when_needed() {
        let idx = roles();
        let r = idx.search("backned", 5);
        assert_eq!(names(&r), ["Backend Engineer"]);
        assert_eq!(r[0].1, Match::Typo);
        assert!(
            roles()
                .search("bac", 5)
                .iter()
                .all(|(_, m)| *m != Match::Typo)
        );
        // An exact match anywhere means no typo results.
        assert!(
            roles()
                .search("back", 5)
                .iter()
                .all(|(_, m)| *m != Match::Typo)
        );
    }

    #[test]
    fn short_texts_give_what_the_long_way_gives() {
        let idx = roles();
        for q in [
            "a", "ai", "ai ", "en", "eng", "c+", "m", "b", "ba", "bac", "c++",
        ] {
            let quick: Vec<_> = idx
                .search(q, 4)
                .iter()
                .map(|(e, m)| (e.name.clone(), *m))
                .collect();
            let long: Vec<_> = idx
                .search(q, SHORT_KEEP + 1)
                .into_iter()
                .take(4)
                .map(|(e, m)| (e.name.clone(), m))
                .collect();
            assert_eq!(quick, long, "{q:?}");
        }
    }

    #[test]
    fn aliases_find_the_entry() {
        let mut ml = e("Machine Learning Engineer", "ml", 1483);
        ml.aliases = vec!["ML Engineer".into()];
        let idx = Index::new(vec![ml, e("Mechanical Engineer", "other", 2505)]);
        assert_eq!(
            names(&idx.search("ml eng", 5)),
            ["Machine Learning Engineer"]
        );
    }

    #[test]
    fn symbols_in_names_match() {
        assert_eq!(names(&roles().search("c++", 5)), ["C++ Developer"]);
        assert!(roles().search("", 5).is_empty());
        assert!(roles().search("  /  ", 5).is_empty());
    }

    #[test]
    fn scan_finds_whole_words_once() {
        let s = Scanner::new(vec![
            e("lead a team", "8", 459),
            e("lead", "7", 7291),
            e("staff", "8", 2675),
        ]);
        let found: Vec<_> = s
            .scan("You will Lead a team. Leadership matters; lead, lead!")
            .iter()
            .map(|e| e.name.as_str())
            .collect();
        assert_eq!(found, ["lead a team", "lead"]);
        assert!(s.scan("staffing agency").is_empty());
    }
}
