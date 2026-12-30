//! Job titles to library roles (#86, #90).
//!
//! [`Titles::clean`] turns a title into the key a role is filed under: the same rule builds `roles.tsv` and reads a
//! job's title, so the two always agree. [`RoleMatch`] answers the Roles setting's question for one title: is it one
//! of the roles the user picked, or, when it is not a library role at all, does it name one of them?

use std::collections::{HashMap, HashSet};

use aho_corasick::{AhoCorasick, MatchKind};
use regex::Regex;

use crate::{Entry, normalize};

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

/// Words that mark an internship or a trainee job (#91).
const INTERN: [&str; 4] = ["intern", "internship", "trainee", "apprentice"];

/// An intern title often names the field, not the role ("Software Engineering Intern"): in such a title these
/// words are read as the role word (#91).
const FIELD_TO_ROLE: [(&str, &str); 3] = [
    ("engineering", "engineer"),
    ("development", "developer"),
    ("science", "scientist"),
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

pub struct Titles {
    cut: Regex,
    strip: Regex,
    junk: Regex,
    same: Vec<(&'static str, Regex)>,
}

impl Titles {
    pub fn new() -> Self {
        Titles {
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
    pub fn clean(&self, title: &str) -> Option<(String, String)> {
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

impl Default for Titles {
    fn default() -> Self {
        Self::new()
    }
}

impl Titles {
    /// A text in the form role names are compared in: lowercase, the same spellings made one ("Back-End" is
    /// "backend", "ML" is "machine learning"), every run of other characters one space.
    pub fn plain(&self, text: &str) -> String {
        let mut t = text.to_lowercase();
        for (k, re) in &self.same {
            t = re.replace_all(&t, *k).into_owned();
        }
        normalize(&t)
            .replace('.', " ")
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
    }
}

/// Why a title was kept or dropped by the picked roles.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Verdict<'a> {
    /// The title is this library role, and it was picked.
    Picked(&'a str),
    /// The title is this library role, and it was not picked.
    NotPicked(&'a str),
    /// The title is no library role, but it names this picked one.
    Names(&'a str),
    /// The title is no library role and names none of the picked ones.
    NoRole,
}

impl Verdict<'_> {
    pub fn keep(&self) -> bool {
        matches!(self, Verdict::Picked(_) | Verdict::Names(_))
    }
}

/// The library's roles by key, and the roles one user picked.
pub struct RoleMatch {
    titles: Titles,
    /// key -> the role's name, for every role and every other spelling of it
    roles: HashMap<String, String>,
    picked: HashSet<String>,
    names: Vec<String>,
    phrases: Option<AhoCorasick>,
}

impl RoleMatch {
    /// `roles`: the library's roles; `picked`: the names of the roles the user wants (unknown names are kept as
    /// written, so a role the user typed in still counts).
    pub fn new(roles: &[Entry], picked: &[String]) -> Self {
        let titles = Titles::new();
        let mut map = HashMap::new();
        for e in roles {
            for spelling in std::iter::once(&e.name).chain(&e.aliases) {
                let key = titles
                    .clean(spelling)
                    .map(|(k, _)| k)
                    .unwrap_or_else(|| spelling.to_lowercase());
                map.entry(key).or_insert_with(|| e.name.clone());
            }
        }
        let wanted: HashSet<&str> = picked.iter().map(String::as_str).collect();
        let mut names = Vec::new();
        let mut patterns = Vec::new();
        for e in roles.iter().filter(|e| wanted.contains(e.name.as_str())) {
            for spelling in std::iter::once(&e.name).chain(&e.aliases) {
                names.push(e.name.clone());
                patterns.push(format!(" {} ", titles.plain(spelling)));
            }
        }
        let known: HashSet<&str> = roles.iter().map(|e| e.name.as_str()).collect();
        for p in picked.iter().filter(|p| !known.contains(p.as_str())) {
            names.push(p.clone());
            patterns.push(format!(" {} ", titles.plain(p)));
        }
        let phrases = (!patterns.is_empty()).then(|| {
            AhoCorasick::builder()
                .match_kind(MatchKind::LeftmostLongest)
                .build(&patterns)
                .expect("role phrases build")
        });
        RoleMatch {
            titles,
            roles: map,
            picked: picked.iter().cloned().collect(),
            names,
            phrases,
        }
    }

    /// The library role a title is, if any.
    pub fn role_of(&self, title: &str) -> Option<&str> {
        let (key, _) = self.titles.clean(title)?;
        self.roles.get(&key).map(String::as_str)
    }

    pub fn judge(&self, title: &str) -> Verdict<'_> {
        if let Some(role) = self.role_of(title) {
            return if self.picked.contains(role) {
                Verdict::Picked(role)
            } else {
                Verdict::NotPicked(role)
            };
        }
        let mut text = format!(" {} ", self.titles.plain(title));
        if INTERN.iter().any(|w| text.contains(&format!(" {w} "))) {
            for (field, role) in FIELD_TO_ROLE {
                text = text.replace(&format!(" {field} "), &format!(" {role} "));
            }
        }
        match self.phrases.as_ref().and_then(|ac| ac.find(&text)) {
            Some(m) => Verdict::Names(&self.names[m.pattern().as_usize()]),
            None => Verdict::NoRole,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn e(name: &str, aliases: &[&str]) -> Entry {
        Entry {
            name: name.into(),
            group: "agent_llm".into(),
            count: 1,
            aliases: aliases.iter().map(|a| a.to_string()).collect(),
        }
    }

    fn lib() -> Vec<Entry> {
        vec![
            e("AI Engineer", &["Artificial Intelligence Engineer"]),
            e("Data Engineer", &[]),
            e("Backend Engineer", &[]),
            e("Machine Learning Engineer", &["ML Engineer"]),
            e("Sales Engineer", &[]),
        ]
    }

    fn picked(names: &[&str]) -> RoleMatch {
        RoleMatch::new(
            &lib(),
            &names.iter().map(|n| n.to_string()).collect::<Vec<_>>(),
        )
    }

    #[test]
    fn a_title_that_is_a_role_is_kept_only_if_picked() {
        let m = picked(&["AI Engineer", "Backend Engineer"]);
        assert_eq!(
            m.judge("Sr. Back-End Engineer (Remote)"),
            Verdict::Picked("Backend Engineer")
        );
        assert_eq!(
            m.judge("Artificial Intelligence Engineer II"),
            Verdict::Picked("AI Engineer")
        );
        assert_eq!(
            m.judge("Sales Engineer"),
            Verdict::NotPicked("Sales Engineer")
        );
        assert!(!m.judge("Senior Data Engineer, Platform").keep());
    }

    #[test]
    fn a_title_that_is_no_role_is_kept_when_it_names_a_picked_one() {
        let m = picked(&["Data Engineer", "Machine Learning Engineer"]);
        assert_eq!(
            m.judge("Data Engineer-Data Platforms-Snowflake"),
            Verdict::Names("Data Engineer")
        );
        assert_eq!(
            m.judge("Lead ML Engineer/Researcher x"),
            Verdict::Names("Machine Learning Engineer")
        );
        assert_eq!(m.judge("Head of Data"), Verdict::NoRole);
        // A whole name only: "data engineering" is not "data engineer".
        assert_eq!(m.judge("Manager, Data Engineering"), Verdict::NoRole);
    }

    #[test]
    fn an_intern_title_that_names_the_field_names_the_role() {
        let m = picked(&["Data Engineer", "Machine Learning Engineer"]);
        assert_eq!(
            m.judge("Data Engineering Intern"),
            Verdict::Names("Data Engineer")
        );
        assert_eq!(
            m.judge("Machine Learning Engineering Internship - Summer"),
            Verdict::Names("Machine Learning Engineer")
        );
        assert_eq!(m.judge("Data Engineering Lead"), Verdict::NoRole);
    }

    #[test]
    fn a_typed_role_the_library_lacks_still_counts() {
        let m = picked(&["LLM Engineer"]);
        assert_eq!(
            m.judge("LLM Engineer - Agents"),
            Verdict::Names("LLM Engineer")
        );
        assert!(!picked(&[]).judge("AI Engineer").keep());
    }
}
