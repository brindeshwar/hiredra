//! A list of words and phrases found in a text on whole words, case ignored (#91).
//!
//! The Experience setting's checks (title words, the description's opening line, senior phrases) use it. It finds
//! what Python's `(?<!\w)term(?!\w)` with `re.IGNORECASE` finds, which the filter used before; the two were compared
//! on every job before it was adopted.

use aho_corasick::{AhoCorasick, MatchKind};

pub struct Words {
    terms: Vec<String>,
    ac: Option<AhoCorasick>,
    longest: Option<AhoCorasick>,
}

fn word_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

impl Words {
    pub fn new(terms: &[String]) -> Self {
        let lowered: Vec<String> = terms.iter().map(|t| t.to_lowercase()).collect();
        let any = !lowered.iter().all(String::is_empty);
        let build = |kind| {
            any.then(|| {
                AhoCorasick::builder()
                    .match_kind(kind)
                    .build(&lowered)
                    .expect("word list builds")
            })
        };
        Words {
            terms: terms.to_vec(),
            ac: build(MatchKind::Standard),
            longest: build(MatchKind::LeftmostLongest),
        }
    }

    /// The listed terms found in `text`, each once, in list order.
    pub fn hits(&self, text: &str) -> Vec<&str> {
        let Some(ac) = &self.ac else {
            return Vec::new();
        };
        let lower = text.to_lowercase();
        let mut seen = vec![false; self.terms.len()];
        for m in ac.find_overlapping_iter(&lower) {
            let i = m.pattern().as_usize();
            if seen[i] || m.start() == m.end() {
                continue;
            }
            let before = lower[..m.start()].chars().next_back();
            let after = lower[m.end()..].chars().next();
            if !before.is_some_and(word_char) && !after.is_some_and(word_char) {
                seen[i] = true;
            }
        }
        self.terms
            .iter()
            .zip(seen)
            .filter(|(_, s)| *s)
            .map(|(t, _)| t.as_str())
            .collect()
    }

    /// The listed terms said in `text` as separate phrases, each once, in the order first seen: where one term is
    /// part of a longer one at the same place ("technical leadership" in "provide technical leadership"), only the
    /// longer counts. Used to count how many senior phrases a job says.
    pub fn distinct(&self, text: &str) -> Vec<&str> {
        let Some(ac) = &self.longest else {
            return Vec::new();
        };
        let lower = text.to_lowercase();
        let mut seen = vec![false; self.terms.len()];
        let mut out = Vec::new();
        for m in ac.find_iter(&lower) {
            let i = m.pattern().as_usize();
            let before = lower[..m.start()].chars().next_back();
            let after = lower[m.end()..].chars().next();
            if !seen[i] && !before.is_some_and(word_char) && !after.is_some_and(word_char) {
                seen[i] = true;
                out.push(self.terms[i].as_str());
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn w(terms: &[&str]) -> Words {
        Words::new(&terms.iter().map(|t| t.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn whole_words_only_in_list_order() {
        let m = w(&["lead", "senior", "sr.", "lead a team"]);
        assert_eq!(
            m.hits("You will LEAD A TEAM as a Senior engineer."),
            ["lead", "senior", "lead a team"]
        );
        assert!(m.hits("leadership and seniority").is_empty());
        assert_eq!(m.hits("Sr. Engineer"), ["sr."]);
        assert!(m.hits("").is_empty());
    }

    #[test]
    fn a_phrase_inside_a_longer_one_counts_once() {
        let m = w(&[
            "technical leadership",
            "provide technical leadership",
            "lead teams",
        ]);
        let text =
            "You will provide technical leadership and lead teams; technical leadership matters.";
        assert_eq!(
            m.distinct(text),
            [
                "provide technical leadership",
                "lead teams",
                "technical leadership"
            ]
        );
        assert_eq!(
            m.distinct("We provide technical leadership."),
            ["provide technical leadership"]
        );
    }

    #[test]
    fn accents_and_digits_are_word_characters() {
        let m = w(&["sénior", "iii"]);
        assert_eq!(m.hits("Développeur SÉNIOR"), ["sénior"]);
        assert!(m.hits("iii2 aiii").is_empty());
        assert_eq!(m.hits("Engineer III."), ["iii"]);
    }
}
