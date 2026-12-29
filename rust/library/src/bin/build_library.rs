//! Builds the library folder (#88, #89) from the jobs in the database and the downloaded lists.
//!
//! Run from the repo root: `cargo run --release --features build --bin build-library` (in `rust/`, with
//! `--manifest-path`). It reads `HIREDRA_DATABASE_URL` (or `.env`), `hiredra/skill_dict.json`,
//! `hiredra/geonames_cities.tsv`, `data/library/sources/` and `library/sources/`, and writes `library/*.tsv`.
//! Nothing in the database changes. Every number in the files is counted from the jobs; the hand-chosen parts are
//! the candidate level words, the key words phrases are mined around, and `library/sources/wording.tsv`.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::env;
use std::error::Error;
use std::fs;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::io::Write;
use std::path::Path;
use std::time::Instant;

use hiredra_library::skilltag::Tagger;
use postgres::fallible_iterator::FallibleIterator;
use postgres::{Client, NoTls};
use regex::Regex;

type Res<T> = Result<T, Box<dyn Error>>;

// ---------------------------------------------------------------- role names

/// The last word a role name must end with (or the whole name, for "member of technical staff").
const ROLE_NOUNS: [&str; 9] = [
    "engineer",
    "developer",
    "scientist",
    "analyst",
    "architect",
    "programmer",
    "researcher",
    "administrator",
    "tester",
];

/// Level and job-type words taken out of a title before it becomes a role name.
const STRIP: [&str; 24] = [
    "senior",
    "sr",
    "jr",
    "junior",
    "lead",
    "principal",
    "staff",
    "chief",
    "associate",
    "intern",
    "internship",
    "trainee",
    "graduate",
    "fresher",
    "apprentice",
    "entry",
    "i",
    "ii",
    "iii",
    "iv",
    "remote",
    "hybrid",
    "contract",
    "contractor",
];

/// Spellings that mean the same role word; the left one is what the name is filed under.
const SAME: [(&str, &str); 12] = [
    ("backend", r"\bback[ -]end\b"),
    ("frontend", r"\bfront[ -]end\b"),
    ("full stack", r"\bfull[ -]?stack\b"),
    ("ai", r"\bartificial intelligence\b"),
    ("ai ml", r"\b(ai ?[/&-] ?ml|ml ?[/&-] ?ai|ai and ml)\b"),
    ("machine learning", r"\bml\b"),
    ("generative ai", r"\bgen ?ai\b"),
    ("software development engineer", r"\bsde\b"),
    ("software engineer", r"\bswe\b"),
    ("devops", r"\bdev ?ops\b"),
    ("site reliability", r"\bsre\b"),
    ("member of technical staff", r"\bmts\b"),
];

struct Roles {
    cut: Regex,
    strip: Regex,
    junk: Regex,
    same: Vec<(&'static str, Regex)>,
}

impl Roles {
    fn new() -> Self {
        Roles {
            cut: Regex::new(r"\s[-–—|/:]\s|[,(\[|:]| - ").unwrap(),
            strip: Regex::new(&format!(r"(?i)\b({}|\d+)\b\.?", STRIP.join("|"))).unwrap(),
            junk: Regex::new(r"[^a-zA-Z0-9+#./& -]").unwrap(),
            same: SAME
                .iter()
                .map(|(k, p)| (*k, Regex::new(p).unwrap()))
                .collect(),
        }
    }

    /// (the key a role is filed under, the title as written with level words taken out), or None if the title
    /// is not a role name. "Sr. Back-End Engineer (Remote)" -> ("backend engineer", "Back-End Engineer").
    fn clean(&self, title: &str) -> Option<(String, String)> {
        let first = self.cut.split(title).next()?.trim();
        if self.junk.is_match(first) {
            return None;
        }
        let protected = first.to_lowercase().contains("technical staff");
        let shown = if protected {
            first.to_owned()
        } else {
            self.strip.replace_all(first, " ").into_owned()
        };
        let shown = shown.split_whitespace().collect::<Vec<_>>().join(" ");
        let shown = shown
            .trim_matches(|c: char| c == '.' || c == '-' || c == '&' || c == '/')
            .trim()
            .to_owned();
        let mut key = shown.to_lowercase();
        for (k, re) in &self.same {
            key = re.replace_all(&key, *k).into_owned();
        }
        let key = key.split_whitespace().collect::<Vec<_>>().join(" ");
        let last = key.rsplit(' ').next()?;
        let ok = ROLE_NOUNS.contains(&last) || key.ends_with("member of technical staff");
        if !ok
            || key.len() < 5
            || key.len() > 45
            || key.split(' ').count() > 6
            || ROLE_NOUNS.contains(&key.as_str())
        {
            return None;
        }
        Some((key, shown))
    }
}

// ---------------------------------------------------------------- level words and phrases

/// The candidate level words; how many years each asks is measured, not assumed.
const LEVEL_WORDS: [&str; 28] = [
    "intern",
    "internship",
    "trainee",
    "fresher",
    "graduate",
    "apprentice",
    "entry level",
    "junior",
    "jr",
    "associate",
    "ii",
    "iii",
    "iv",
    "senior",
    "sr",
    "lead",
    "staff",
    "principal",
    "distinguished",
    "architect",
    "manager",
    "head",
    "director",
    "vice president",
    "vp",
    "chief",
    "fellow",
    "specialist",
];

/// Phrases are mined only around these words (leading people, owning direction), as 2 to 4 word runs.
const KEY: [&str; 17] = [
    "mentor",
    "mentoring",
    "mentorship",
    "lead",
    "leading",
    "leadership",
    "manage",
    "managing",
    "management",
    "team",
    "reports",
    "hire",
    "hiring",
    "architecture",
    "strategy",
    "strategic",
    "roadmap",
];

const STOP: [&str; 22] = [
    "the", "a", "an", "and", "of", "to", "in", "for", "with", "our", "you", "we", "on", "or", "as",
    "is", "be", "will", "your", "their", "this", "that",
];

fn median(hist: &[u32; 26]) -> f64 {
    let n: u32 = hist.iter().sum();
    let (mut seen, half) = (0, n.div_ceil(2));
    for (y, &c) in hist.iter().enumerate() {
        seen += c;
        if seen >= half {
            return y as f64;
        }
    }
    0.0
}

fn share_above(hist: &[u32; 26], years: usize) -> f64 {
    let n: u32 = hist.iter().sum();
    hist[years + 1..].iter().sum::<u32>() as f64 / n.max(1) as f64
}

fn words(text: &str) -> Vec<&str> {
    text.split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect()
}

// ---------------------------------------------------------------- small helpers

fn database_url() -> Res<String> {
    if let Ok(u) = env::var("HIREDRA_DATABASE_URL") {
        return Ok(u);
    }
    let text = fs::read_to_string(".env")
        .map_err(|_| "HIREDRA_DATABASE_URL is not set and there is no .env")?;
    text.lines()
        .filter_map(|l| l.trim().strip_prefix("HIREDRA_DATABASE_URL="))
        .map(|v| v.trim().trim_matches('"').to_owned())
        .next()
        .ok_or_else(|| "HIREDRA_DATABASE_URL is not in .env".into())
}

fn tsv(path: &str, header: &str, rows: &[String]) -> Res<()> {
    let mut f = fs::File::create(path)?;
    writeln!(f, "{header}")?;
    for r in rows {
        writeln!(f, "{r}")?;
    }
    println!("  {path}: {} lines", rows.len());
    Ok(())
}

fn hash(s: &str) -> u64 {
    let mut h = DefaultHasher::new();
    s.hash(&mut h);
    h.finish()
}

fn clean_cell(s: &str) -> String {
    s.replace(['\t', '\n', '\r'], " ")
}

/// Quoted strings in a source file of the downloaded lists (Python tuples, JavaScript arrays).
fn quoted(path: &Path) -> Res<Vec<String>> {
    let text = fs::read_to_string(path)?;
    let re = Regex::new(r#""((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'"#)?;
    Ok(re
        .captures_iter(&text)
        .filter_map(|c| {
            c.get(1)
                .or_else(|| c.get(2))
                .map(|m| m.as_str().replace("\\'", "'").replace("\\\"", "\""))
        })
        .filter(|s| {
            s.len() > 2
                && s.chars()
                    .all(|c| c.is_ascii_alphabetic() || " '-".contains(c))
        })
        .map(|s| s.to_lowercase())
        .collect())
}

const FIELDS: [&str; 6] = ["agent_llm", "backend", "data", "ml", "generic_swe", "other"];

fn cosine(a: &HashMap<usize, f64>, b: &HashMap<usize, f64>) -> f64 {
    let dot: f64 = a
        .iter()
        .map(|(k, v)| v * b.get(k).copied().unwrap_or(0.0))
        .sum();
    let na: f64 = a.values().map(|v| v * v).sum::<f64>().sqrt();
    let nb: f64 = b.values().map(|v| v * v).sum::<f64>().sqrt();
    if na == 0.0 || nb == 0.0 {
        0.0
    } else {
        dot / (na * nb)
    }
}

fn main() -> Res<()> {
    let start = Instant::now();
    let mut db = Client::connect(&database_url()?, NoTls)?;
    let roles = Roles::new();
    fs::create_dir_all("library")?;
    println!("Building the library into library/");

    // ---- pass 1: every title (role names, their fields, the level words)
    let mut count: HashMap<String, u64> = HashMap::new();
    let mut shown: HashMap<String, HashMap<String, u64>> = HashMap::new();
    let mut votes: HashMap<String, [u32; 6]> = HashMap::new();
    let mut level: BTreeMap<&str, [u32; 26]> = BTreeMap::new();
    let mut jobs = 0u64;
    let mut it = db.query_raw(
        "select title, domain_bucket, years_required from jobs where title is not null and duplicate_of is null",
        std::iter::empty::<&str>(),
    )?;
    while let Some(row) = it.next()? {
        jobs += 1;
        let title: &str = row.get(0);
        let field: Option<&str> = row.get(1);
        let years: Option<i32> = row.get(2);
        if let Some((key, as_written)) = roles.clean(title) {
            *count.entry(key.clone()).or_default() += 1;
            *shown
                .entry(key.clone())
                .or_default()
                .entry(as_written)
                .or_default() += 1;
            if let Some(f) = field.and_then(|f| FIELDS.iter().position(|x| *x == f)) {
                votes.entry(key).or_default()[f] += 1;
            }
        }
        if let Some(y) = years {
            let lower = title.to_lowercase();
            let w = words(&lower);
            let mut found: HashSet<&'static str> = w
                .iter()
                .filter_map(|x| LEVEL_WORDS.iter().copied().find(|l| l == x))
                .collect();
            for pair in w.windows(2) {
                let p = format!("{} {}", pair[0], pair[1]);
                if let Some(&lw) = LEVEL_WORDS.iter().find(|&&l| l == p) {
                    found.insert(lw);
                }
            }
            for lw in found {
                level.entry(lw).or_insert([0; 26])[(y.clamp(0, 25)) as usize] += 1;
            }
        }
    }
    drop(it);
    let role_keys: HashSet<String> = count
        .iter()
        .filter(|(_, n)| **n >= 20)
        .map(|(k, _)| k.clone())
        .collect();
    println!(
        "  {jobs} jobs read; {} role names seen 20 or more times ({:.0} s)",
        role_keys.len(),
        start.elapsed().as_secs_f64()
    );

    // ---- pass 2: the job texts (skills per role and per field)
    let tagger = Tagger::load(Path::new("hiredra/skill_dict.json"))?;
    let mut skill_ids: HashMap<String, usize> = HashMap::new();
    let mut role_skills: HashMap<String, HashMap<usize, u32>> = HashMap::new();
    let mut role_tagged: HashMap<String, u32> = HashMap::new();
    let mut field_skills: Vec<HashMap<usize, u32>> = vec![HashMap::new(); 6];
    let mut df: HashMap<usize, u32> = HashMap::new();
    let mut tagged = 0u32;
    let t2 = Instant::now();
    let mut it = db.query_raw(
        "select title, description, domain_bucket from jobs where description is not null and title is not null \
         and duplicate_of is null",
        std::iter::empty::<&str>(),
    )?;
    while let Some(row) = it.next()? {
        let title: &str = row.get(0);
        let text: &str = row.get(1);
        let field: Option<&str> = row.get(2);
        let key = roles
            .clean(title)
            .map(|(k, _)| k)
            .filter(|k| role_keys.contains(k));
        let fi = field.and_then(|f| FIELDS.iter().position(|x| *x == f));
        if key.is_none() && fi.is_none() {
            continue;
        }
        let category = match field {
            Some("agent_llm") => Some("ai_engineering"),
            Some("ml") => Some("ml_ai"),
            _ => None,
        };
        let tags = tagger.parse(text, category);
        if tags.len() < 3 {
            continue;
        }
        let ids: Vec<usize> = tags
            .iter()
            .map(|t| {
                let n = skill_ids.len();
                *skill_ids.entry(t.clone()).or_insert(n)
            })
            .collect();
        tagged += 1;
        for &s in &ids {
            *df.entry(s).or_default() += 1;
        }
        if let Some(k) = key {
            *role_tagged.entry(k.clone()).or_default() += 1;
            let m = role_skills.entry(k).or_default();
            for &s in &ids {
                *m.entry(s).or_default() += 1;
            }
        }
        if let Some(f) = fi {
            for &s in &ids {
                *field_skills[f].entry(s).or_default() += 1;
            }
        }
    }
    drop(it);
    println!(
        "  {tagged} job texts tagged with 3 or more skills ({:.0} s)",
        t2.elapsed().as_secs_f64()
    );
    let idf = |s: usize| (tagged as f64 / df[&s] as f64).ln();
    let vector = |m: &HashMap<usize, u32>, n: u32| -> HashMap<usize, f64> {
        m.iter()
            .map(|(&s, &c)| (s, c as f64 / n as f64 * idf(s)))
            .collect()
    };
    let field_vec: Vec<HashMap<usize, f64>> = field_skills
        .iter()
        .map(|m| {
            let n = m.values().copied().max().unwrap_or(1);
            vector(m, n)
        })
        .collect();

    // ---- roles.tsv: the name as most often written, its field, how many jobs, other spellings
    let mut agree = (0, 0);
    let mut out_roles: Vec<(u64, String)> = Vec::new();
    let mut display: HashMap<String, String> = HashMap::new();
    for key in &role_keys {
        let forms = &shown[key];
        let mut by: Vec<(&String, &u64)> = forms.iter().collect();
        by.sort_by(|a, b| b.1.cmp(a.1).then(a.0.cmp(b.0)));
        // Prefer a spelling written out in full ("Machine Learning Engineer" over "ML Engineer").
        let name = by
            .iter()
            .find(|(f, _)| {
                f.to_lowercase()
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
                    == *key
            })
            .unwrap_or(&by[0])
            .0
            .clone();
        let mut aliases: Vec<String> = by
            .iter()
            .filter(|(f, n)| f.to_lowercase() != name.to_lowercase() && **n >= 10)
            .map(|(f, _)| f.to_string())
            .collect();
        aliases.dedup_by_key(|a| a.to_lowercase());
        aliases.truncate(6);
        let v = votes.get(key).copied().unwrap_or([0; 6]);
        let voted = v.iter().sum::<u32>();
        let by_skills = role_skills
            .get(key)
            .filter(|_| role_tagged[key] >= 10)
            .map(|m| {
                let rv = vector(m, role_tagged[key]);
                (0..6)
                    .max_by(|&a, &b| {
                        cosine(&rv, &field_vec[a]).total_cmp(&cosine(&rv, &field_vec[b]))
                    })
                    .unwrap()
            });
        let by_votes = (voted >= 5).then(|| (0..6).max_by_key(|&i| v[i]).unwrap());
        if let (Some(a), Some(b)) = (by_votes, by_skills) {
            agree.1 += 1;
            if a == b {
                agree.0 += 1;
            }
        }
        let Some(field) = by_votes.or(by_skills) else {
            continue;
        };
        display.insert(key.clone(), name.clone());
        out_roles.push((
            count[key],
            format!(
                "{}\t{}\t{}\t{}",
                clean_cell(&name),
                FIELDS[field],
                count[key],
                clean_cell(&aliases.join("|"))
            ),
        ));
    }
    out_roles.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    println!(
        "  field from skills agrees with the field the model gave in {} of {} roles that have both",
        agree.0, agree.1
    );
    tsv(
        "library/roles.tsv",
        "name\tgroup\tcount\taliases",
        &out_roles.into_iter().map(|r| r.1).collect::<Vec<_>>(),
    )?;

    // ---- related.tsv: roles alike by the skills their jobs ask for
    let vecs: Vec<(&String, HashMap<usize, f64>)> = role_skills
        .iter()
        .filter(|(k, _)| role_tagged[*k] >= 30 && display.contains_key(*k))
        .map(|(k, m)| (k, vector(m, role_tagged[k])))
        .collect();
    let mut rel = Vec::new();
    for (a, va) in &vecs {
        let mut near: Vec<(f64, &String)> = vecs
            .iter()
            .filter(|(b, _)| b != a)
            .map(|(b, vb)| (cosine(va, vb), *b))
            .filter(|(s, _)| *s >= 0.30)
            .collect();
        near.sort_by(|x, y| y.0.total_cmp(&x.0));
        for (s, b) in near.into_iter().take(20) {
            rel.push(format!("{}\t{}\t{s:.3}", display[*a], display[b]));
        }
    }
    rel.sort();
    println!("  {} roles have enough tagged jobs to compare", vecs.len());
    tsv("library/related.tsv", "name\tother\tscore", &rel)?;

    // ---- levels.tsv: each level word with the median years its jobs ask
    let mut lv: Vec<(f64, String)> = level
        .iter()
        .filter(|(_, h)| h.iter().sum::<u32>() >= 20)
        .map(|(w, h)| {
            let n: u32 = h.iter().sum();
            (median(h), format!("{w}\t{}\t{n}", median(h)))
        })
        .collect();
    lv.sort_by(|a, b| b.0.total_cmp(&a.0).then(a.1.cmp(&b.1)));
    tsv(
        "library/levels.tsv",
        "name\tgroup\tcount",
        &lv.into_iter().map(|x| x.1).collect::<Vec<_>>(),
    )?;

    // ---- phrases.tsv: phrases in job texts that go with jobs asking many years
    let t3 = Instant::now();
    let key_set: HashSet<&str> = KEY.iter().copied().collect();
    let stop: HashSet<&str> = STOP.iter().copied().collect();
    let grams = |text: &str| -> HashSet<String> {
        let lower = text.chars().take(6000).collect::<String>().to_lowercase();
        let w = words(&lower);
        let mut got = HashSet::new();
        for (i, t) in w.iter().enumerate() {
            if !key_set.contains(t) {
                continue;
            }
            for a in i.saturating_sub(3)..=i {
                for n in 2..=4 {
                    if a + n > w.len() || i >= a + n {
                        continue;
                    }
                    let g = &w[a..a + n];
                    if stop.contains(g[0]) || stop.contains(g[n - 1]) {
                        continue;
                    }
                    got.insert(g.join(" "));
                }
            }
        }
        got
    };
    let query = "select years_required, company_id, description from jobs where years_required is not null \
                 and description is not null and duplicate_of is null";
    let mut freq: HashMap<u64, u32> = HashMap::new();
    let mut it = db.query_raw(query, std::iter::empty::<&str>())?;
    while let Some(row) = it.next()? {
        for g in grams(row.get(2)) {
            *freq.entry(hash(&g)).or_default() += 1;
        }
    }
    drop(it);
    let common: HashSet<u64> = freq
        .into_iter()
        .filter(|(_, n)| *n >= 120)
        .map(|(h, _)| h)
        .collect();
    let mut base = [0u32; 26];
    let mut stats: HashMap<String, ([u32; 26], HashSet<i64>)> = HashMap::new();
    let mut it = db.query_raw(query, std::iter::empty::<&str>())?;
    while let Some(row) = it.next()? {
        let y: i32 = row.get(0);
        let company: Option<i64> = row.get(1);
        base[y.clamp(0, 25) as usize] += 1;
        for g in grams(row.get(2)) {
            if common.contains(&hash(&g)) {
                let e = stats.entry(g).or_insert(([0; 26], HashSet::new()));
                e.0[y.clamp(0, 25) as usize] += 1;
                if let Some(c) = company {
                    e.1.insert(c);
                }
            }
        }
    }
    drop(it);
    let base_above_5 = share_above(&base, 5);
    println!(
        "  jobs that state years: median {}, {:.0}% ask more than 5",
        median(&base),
        100.0 * base_above_5
    );
    let mut ph: Vec<(f64, u32, String)> = stats
        .into_iter()
        // A senior sign, not a topic: its jobs ask a median of 7 years or more, and at least twice as many of them
        // ask for more than 5 as jobs in general do (measured 2026-12-29: 34% of the jobs that state years).
        .filter(|(_, (h, c))| {
            c.len() >= 40 && median(h) >= 7.0 && share_above(h, 5) >= 2.0 * base_above_5
        })
        .map(|(g, (h, _))| {
            let n: u32 = h.iter().sum();
            (median(&h), n, format!("{g}\t{}\t{n}", median(&h)))
        })
        .collect();
    ph.sort_by(|a, b| b.1.cmp(&a.1).then(a.2.cmp(&b.2)));
    println!("  phrases mined ({:.0} s)", t3.elapsed().as_secs_f64());
    tsv(
        "library/phrases.tsv",
        "name\tgroup\tcount",
        &ph.into_iter().map(|x| x.2).collect::<Vec<_>>(),
    )?;

    // ---- wording.tsv: the hand-chosen list, then the downloaded buzzword, weasel-word and cliché lists
    let mut wording: Vec<String> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for line in fs::read_to_string("library/sources/wording.tsv")?
        .lines()
        .skip(1)
    {
        let mut c = line.split('\t');
        if let (Some(w), Some(k)) = (c.next(), c.next())
            && seen.insert(w.to_lowercase())
        {
            wording.push(format!("{w}\t{k}\t0"));
        }
    }
    let src = Path::new("data/library/sources");
    let lists = [
        (
            "buzzword",
            src.join("proselint/checks/industrial_language/corporate_speak.py"),
        ),
        (
            "buzzword",
            src.join("proselint/checks/industrial_language/jargon.py"),
        ),
        (
            "buzzword",
            src.join("proselint/checks/industrial_language/commercialese.py"),
        ),
        (
            "filler",
            src.join("write-good-lists/weasel-words/weasel.js"),
        ),
        ("filler", src.join("write-good-lists/no-cliches/cliches.js")),
    ];
    for (kind, path) in &lists {
        for w in quoted(path)? {
            if seen.insert(w.clone()) {
                wording.push(format!("{w}\t{kind}\t0"));
            }
        }
    }
    tsv("library/wording.tsv", "name\tgroup\tcount", &wording)?;

    // ---- places.tsv and countries.tsv
    let mut places = Vec::new();
    let geo = fs::read_to_string("hiredra/geonames_cities.tsv")?;
    let rows: Vec<&str> = geo.lines().filter(|l| !l.starts_with('#')).collect();
    for (i, l) in rows.iter().enumerate() {
        let c: Vec<&str> = l.split('\t').collect();
        if c.len() < 3 {
            continue;
        }
        let aliases: Vec<&str> = c[2]
            .split('|')
            .filter(|a| !a.ends_with('*') && a.is_ascii() && !a.eq_ignore_ascii_case(c[0]))
            .take(8)
            .collect();
        places.push(format!(
            "{}\t{}\t{}\t{}",
            c[0],
            c[1].to_uppercase(),
            rows.len() - i,
            aliases.join("|")
        ));
    }
    tsv("library/places.tsv", "name\tgroup\tcount\taliases", &places)?;
    let mut per_country: HashMap<String, u64> = HashMap::new();
    let mut it = db.query_raw(
        "select c, count(*) from jobs, unnest(countries) c where duplicate_of is null group by c",
        std::iter::empty::<&str>(),
    )?;
    while let Some(row) = it.next()? {
        let c: String = row.get(0);
        let n: i64 = row.get(1);
        per_country.insert(c.to_uppercase(), n as u64);
    }
    drop(it);
    let rename: HashMap<&str, &str> = [
        ("GB", "United Kingdom"),
        ("KR", "South Korea"),
        ("KP", "North Korea"),
    ]
    .into();
    let mut countries = Vec::new();
    for l in fs::read_to_string(src.join("iso3166.tab"))?
        .lines()
        .filter(|l| !l.starts_with('#'))
    {
        if let Some((code, name)) = l.split_once('\t') {
            let name = rename.get(code).copied().unwrap_or(name);
            countries.push((
                per_country.get(code).copied().unwrap_or(0),
                format!(
                    "{name}\t{code}\t{}",
                    per_country.get(code).copied().unwrap_or(0)
                ),
            ));
        }
    }
    countries.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    tsv(
        "library/countries.tsv",
        "name\tgroup\tcount",
        &countries.into_iter().map(|x| x.1).collect::<Vec<_>>(),
    )?;

    println!("Done in {:.0} s", start.elapsed().as_secs_f64());
    Ok(())
}
