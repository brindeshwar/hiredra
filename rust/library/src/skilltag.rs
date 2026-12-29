//! The skill dictionary tagger in Rust: the same rules as `hiredra/skilltag.py` (freehire's `skilltag.Parse`,
//! D10.3), over the same `hiredra/skill_dict.json`. The library build uses it to learn which skills each role's
//! jobs ask for (#89). It must give exactly the Python tagger's tags: the tests check freehire's own cases, and a
//! check on real jobs compares the two.
//!
//! Speed comes from one pass of Aho-Corasick over the lowercased text that finds every place any phrase (or the
//! first word of a longer phrase) occurs; the per-phrase rules then run only where something was found.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs;
use std::io;
use std::path::Path;

use aho_corasick::{AhoCorasick, MatchKind};
use regex::Regex;
use serde::Deserialize;

#[derive(Deserialize)]
struct Scoped {
    canonical: String,
    categories: Vec<String>,
}

#[derive(Deserialize)]
struct Dict {
    word_aliases: HashMap<String, String>,
    ambiguous_words: Vec<String>,
    proper_noun_words: Vec<String>,
    phrase_aliases: Vec<(String, String)>,
    non_corroborating_phrases: Vec<String>,
    shared_acronyms: HashMap<String, String>,
    category_scoped_acronyms: HashMap<String, Scoped>,
}

/// A phrase alias: a single token found by Aho-Corasick, or several words whose separators may be any run of
/// `-`, `_` or white space (a regex, tried only when its first word occurs).
struct Phrase {
    canonical: usize,
    multi: Option<Regex>,
}

pub struct Tagger {
    names: Vec<String>,
    word_aliases: HashMap<String, usize>,
    ambiguous: HashSet<String>,
    proper_nouns: HashSet<String>,
    non_corroborating: HashSet<usize>,
    shared_acronyms: Vec<(String, usize)>,
    scoped_acronyms: Vec<(String, usize, Vec<String>)>,
    phrases: Vec<Phrase>,
    ac: AhoCorasick,
    // Aho-Corasick pattern -> the phrases that pattern is (a single token) or starts (a multi-word phrase).
    pattern_phrases: Vec<Vec<usize>>,
    html: Regex,
    url: Regex,
    word_token: Regex,
}

fn word_char(c: char) -> bool {
    // Python's `ch.isalpha() or ch.isdecimal()`: letters and decimal digits.
    (c.is_alphabetic() && !is_mark_or_letter_number(c))
        || c.is_ascii_digit()
        || (!c.is_ascii() && unicode_decimal(c))
}

fn unicode_decimal(c: char) -> bool {
    // Every Unicode block of decimal digits (Nd) starts at a code point ending in 0 and runs ten long; the blocks
    // used in job texts are listed. A digit outside them is treated as not a word character (Python would differ
    // only for scripts no job in the database uses).
    const STARTS: [u32; 12] = [
        0x660, 0x6F0, 0x7C0, 0x966, 0x9E6, 0xA66, 0xAE6, 0xB66, 0xBE6, 0xC66, 0xCE6, 0xFF10,
    ];
    let u = c as u32;
    STARTS.iter().any(|&s| (s..s + 10).contains(&u))
}

fn is_mark_or_letter_number(c: char) -> bool {
    // Rust's Alphabetic property also counts combining vowel signs (Mn, Mc) and letter numbers (Nl), which
    // Python's isalpha does not. These ranges are the ones in Indic scripts and Roman numerals.
    let u = c as u32;
    matches!(u, 0x0900..=0x0903 | 0x093A..=0x094F | 0x0951..=0x0957 | 0x0962..=0x0963 | 0x0981..=0x0983
        | 0x09BC..=0x09D7 | 0x09E2..=0x09E3 | 0x0A01..=0x0A03 | 0x0A3C..=0x0A51 | 0x0A70..=0x0A71 | 0x0A75
        | 0x0A81..=0x0A83 | 0x0ABC..=0x0AD0 | 0x0AE2..=0x0AE3 | 0x0B01..=0x0B03 | 0x0B3C..=0x0B57
        | 0x0B82 | 0x0BBE..=0x0BD7 | 0x0C00..=0x0C04 | 0x0C3C..=0x0C56 | 0x0C81..=0x0C83 | 0x0CBC..=0x0CD6
        | 0x0D00..=0x0D03 | 0x0D3B..=0x0D57 | 0x2160..=0x2188)
        && !matches!(
            u,
            0x093D | 0x0950 | 0x09BD | 0x0ABD | 0x0B3D | 0x0C3D | 0x0CBD | 0x0D3D
        )
}

fn before(s: &str, i: usize) -> Option<char> {
    s[..i].chars().next_back()
}

fn after(s: &str, i: usize) -> Option<char> {
    s[i..].chars().next()
}

fn unicode_boundary(s: &str, start: usize, end: usize) -> bool {
    !before(s, start).is_some_and(word_char) && !after(s, end).is_some_and(word_char)
}

fn tech_boundary(s: &str, start: usize, end: usize) -> bool {
    !before(s, start).is_some_and(|c| c == '.' || c == '-') && unicode_boundary(s, start, end)
}

/// Does `term` occur in `s` at a place `boundary` accepts? Every occurrence is tried, overlapping ones too.
fn contains(s: &str, term: &str, boundary: fn(&str, usize, usize) -> bool) -> bool {
    if term.is_empty() {
        return false;
    }
    let mut from = 0;
    while let Some(i) = s[from..].find(term) {
        let at = from + i;
        if boundary(s, at, at + term.len()) {
            return true;
        }
        from = at + s[at..].chars().next().map_or(1, char::len_utf8);
    }
    false
}

/// Python's `str.strip()`: Unicode white space plus the four ASCII separators Python also counts.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

fn capitalized(word: &str) -> String {
    let mut c = word.chars();
    match c.next() {
        Some(f) => f.to_uppercase().chain(c).collect(),
        None => String::new(),
    }
}

impl Tagger {
    pub fn load(path: &Path) -> io::Result<Self> {
        let text = fs::read_to_string(path)?;
        let d: Dict = serde_json::from_str(&text)
            .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
        let mut names: Vec<String> = Vec::new();
        let mut ids: HashMap<String, usize> = HashMap::new();
        let mut id = |name: &str, names: &mut Vec<String>| {
            *ids.entry(name.to_owned()).or_insert_with(|| {
                names.push(name.to_owned());
                names.len() - 1
            })
        };
        let word_aliases = d
            .word_aliases
            .iter()
            .map(|(w, c)| (w.clone(), id(c, &mut names)))
            .collect();
        let non_corroborating = d
            .non_corroborating_phrases
            .iter()
            .map(|c| id(c, &mut names))
            .collect();
        let shared_acronyms = d
            .shared_acronyms
            .iter()
            .map(|(s, c)| (s.clone(), id(c, &mut names)))
            .collect();
        let scoped_acronyms = d
            .category_scoped_acronyms
            .iter()
            .map(|(s, v)| {
                (
                    s.clone(),
                    id(&v.canonical, &mut names),
                    v.categories.clone(),
                )
            })
            .collect();
        let sep = Regex::new(r"[-_\t\n\x0c\r ]+").expect("separator");
        let mut patterns: Vec<String> = Vec::new();
        let mut pattern_ids: HashMap<String, usize> = HashMap::new();
        let mut pattern_phrases: Vec<Vec<usize>> = Vec::new();
        let mut phrases = Vec::new();
        for (canonical, alias) in &d.phrase_aliases {
            let lower = alias.to_lowercase();
            let segs: Vec<&str> = sep.split(&lower).filter(|s| !s.is_empty()).collect();
            let (key, multi) = if segs.len() <= 1 {
                (lower.clone(), None)
            } else {
                let body: Vec<String> = segs.iter().map(|s| regex::escape(s)).collect();
                let re = Regex::new(&body.join(r"[-_\t\n\x0c\r ]+")).expect("phrase pattern");
                (segs[0].to_owned(), Some(re))
            };
            if key.is_empty() {
                continue;
            }
            let p = *pattern_ids.entry(key.clone()).or_insert_with(|| {
                patterns.push(key);
                pattern_phrases.push(Vec::new());
                patterns.len() - 1
            });
            pattern_phrases[p].push(phrases.len());
            phrases.push(Phrase {
                canonical: id(canonical, &mut names),
                multi,
            });
        }
        let ac = AhoCorasick::builder()
            .match_kind(MatchKind::Standard)
            .build(&patterns)
            .expect("phrase automaton");
        Ok(Tagger {
            names,
            word_aliases,
            ambiguous: d.ambiguous_words.into_iter().collect(),
            proper_nouns: d.proper_noun_words.into_iter().collect(),
            non_corroborating,
            shared_acronyms,
            scoped_acronyms,
            phrases,
            ac,
            pattern_phrases,
            html: Regex::new(r"<[^>]*>").expect("html"),
            url: Regex::new(r"(?i)(?-u:\b)(?:https?://|www\.)[^\t\n\x0c\r ]+").expect("url"),
            word_token: Regex::new(r"[\p{L}\p{N}]+").expect("word token"),
        })
    }

    /// The dictionary skill slugs `text` names, sorted. `category` (a freehire job category) only unlocks that
    /// category's acronyms.
    pub fn parse(&self, text: &str, category: Option<&str>) -> Vec<String> {
        let mut strong: BTreeSet<usize> = BTreeSet::new();
        let mut weak: BTreeSet<usize> = BTreeSet::new();
        let mut standalone: BTreeSet<usize> = BTreeSet::new();

        let no_tags = self.html.replace_all(text, " ");
        let cased = self.url.replace_all(&no_tags, " ");
        for (surface, c) in &self.shared_acronyms {
            if contains(&cased, surface, unicode_boundary) {
                strong.insert(*c);
            }
        }
        if let Some(cat) = category {
            for (surface, c, cats) in &self.scoped_acronyms {
                if cats.iter().any(|x| x == cat) && contains(&cased, surface, unicode_boundary) {
                    strong.insert(*c);
                }
            }
        }

        let lowered = cased.to_lowercase();
        let norm = py_strip(&lowered);
        // Phrases: a single token counts if any occurrence has a tech boundary; a longer phrase is tried only when
        // its first word occurs somewhere.
        let mut done = vec![false; self.phrases.len()];
        for m in self.ac.find_overlapping_iter(norm) {
            for &pi in &self.pattern_phrases[m.pattern().as_usize()] {
                if done[pi] {
                    continue;
                }
                let ph = &self.phrases[pi];
                let hit = match &ph.multi {
                    None => tech_boundary(norm, m.start(), m.end()),
                    Some(re) => {
                        done[pi] = true; // the regex looks at the whole text once
                        re.find_iter(norm)
                            .any(|x| tech_boundary(norm, x.start(), x.end()))
                    }
                };
                if hit {
                    done[pi] = true;
                    if self.non_corroborating.contains(&ph.canonical) {
                        standalone.insert(ph.canonical);
                    } else {
                        strong.insert(ph.canonical);
                    }
                }
            }
        }

        let mut lowercase_only: HashMap<&str, bool> = HashMap::new();
        for tok in self.word_token.find_iter(norm).map(|m| m.as_str()) {
            let Some(&c) = self.word_aliases.get(tok) else {
                continue;
            };
            if !self.ambiguous.contains(tok) {
                strong.insert(c);
                continue;
            }
            if self.proper_nouns.contains(tok) {
                let only = *lowercase_only.entry(tok).or_insert_with(|| {
                    !(contains(&cased, &capitalized(tok), unicode_boundary)
                        || contains(&cased, &tok.to_uppercase(), unicode_boundary))
                });
                if only {
                    continue;
                }
            }
            weak.insert(c);
        }

        if !strong.is_empty() {
            strong.extend(weak);
        }
        let mut out: Vec<String> = strong
            .union(&standalone)
            .map(|&i| self.names[i].clone())
            .collect();
        out.sort_unstable();
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    #[derive(Deserialize)]
    struct Case {
        text: String,
        category: Option<String>,
        tags: Vec<String>,
    }

    fn repo() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    #[test]
    fn freehire_cases_match() {
        let t = Tagger::load(&repo().join("hiredra/skill_dict.json")).unwrap();
        let text =
            fs::read_to_string(repo().join("tests/fixtures/freehire_skilltag_cases.json")).unwrap();
        let cases: Vec<Case> = serde_json::from_str(&text).unwrap();
        let mut wrong = Vec::new();
        for c in &cases {
            let got = t.parse(&c.text, c.category.as_deref());
            if got != c.tags {
                wrong.push(format!(
                    "{:?}: got {got:?}, want {:?}",
                    c.text.chars().take(60).collect::<String>(),
                    c.tags
                ));
            }
        }
        assert!(
            wrong.is_empty(),
            "{} of {} cases differ:\n{}",
            wrong.len(),
            cases.len(),
            wrong.join("\n")
        );
    }
}
