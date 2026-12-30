//! The Python service's link to the library (#89): one module, loaded in the same process.

use std::path::PathBuf;

use library as lib;
use pyo3::exceptions::{PyKeyError, PyOSError};
use pyo3::prelude::*;

/// The library folder, loaded once.
#[pyclass(frozen, module = "hiredra_library")]
struct Library {
    inner: lib::Library,
}

fn match_name(m: lib::Match) -> &'static str {
    match m {
        lib::Match::Start => "start",
        lib::Match::Word => "word",
        lib::Match::Typo => "typo",
    }
}

#[pymethods]
impl Library {
    #[new]
    fn new(path: PathBuf) -> PyResult<Self> {
        lib::Library::load(&path)
            .map(|inner| Library { inner })
            .map_err(|e| PyOSError::new_err(e.to_string()))
    }

    /// The kinds the search box can search, sorted.
    fn kinds(&self) -> Vec<String> {
        let mut k: Vec<String> = self.inner.indexes.keys().cloned().collect();
        k.sort();
        k
    }

    /// Up to `limit` entries for what was typed: (name, group, count, how it matched).
    #[pyo3(signature = (kind, query, limit = 10))]
    fn search(
        &self,
        kind: &str,
        query: &str,
        limit: usize,
    ) -> PyResult<Vec<(String, String, u64, &'static str)>> {
        let index = self
            .inner
            .indexes
            .get(kind)
            .ok_or_else(|| PyKeyError::new_err(kind.to_owned()))?;
        Ok(index
            .search(query, limit)
            .into_iter()
            .map(|(e, m)| (e.name.clone(), e.group.clone(), e.count, match_name(m)))
            .collect())
    }

    /// Every entry of `kind` found in `text` on whole words: (name, group).
    fn scan(&self, kind: &str, text: &str) -> PyResult<Vec<(String, String)>> {
        let scanner = self
            .inner
            .scanners
            .get(kind)
            .ok_or_else(|| PyKeyError::new_err(kind.to_owned()))?;
        Ok(scanner
            .scan(text)
            .into_iter()
            .map(|e| (e.name.clone(), e.group.clone()))
            .collect())
    }

    /// The roles most alike to `name`, with how alike they are (0 to 1).
    #[pyo3(signature = (name, limit = 12))]
    fn related(&self, name: &str, limit: usize) -> Vec<(String, f32)> {
        self.inner
            .related
            .get(name)
            .map(|v| v.iter().take(limit).cloned().collect())
            .unwrap_or_default()
    }

    /// A matcher for the roles a user picked (the Roles setting): see `Roles.judge`.
    fn roles(&self, picked: Vec<String>) -> PyResult<Roles> {
        let index = self
            .inner
            .indexes
            .get("roles")
            .ok_or_else(|| PyKeyError::new_err("roles"))?;
        Ok(Roles {
            inner: lib::titles::RoleMatch::new(index.entries(), &picked),
        })
    }

    /// The named roles as (name, field, count of jobs); a name the library lacks is left out.
    fn roles_info(&self, names: Vec<String>) -> PyResult<Vec<(String, String, u64)>> {
        let index = self
            .inner
            .indexes
            .get("roles")
            .ok_or_else(|| PyKeyError::new_err("roles"))?;
        let by: std::collections::HashMap<&str, &lib::Entry> = index
            .entries()
            .iter()
            .map(|e| (e.name.as_str(), e))
            .collect();
        Ok(names
            .iter()
            .filter_map(|n| by.get(n.as_str()))
            .map(|e| (e.name.clone(), e.group.clone(), e.count))
            .collect())
    }
}

/// The roles one user picked, checked against job titles.
#[pyclass(frozen, module = "hiredra_library")]
struct Roles {
    inner: lib::titles::RoleMatch,
}

#[pymethods]
impl Roles {
    /// (keep, how, role) for a title. `how` is "picked" or "not picked" when the title is that library role,
    /// "names" when it is no library role but names a picked one, and "none" otherwise (role is then "").
    fn judge(&self, title: &str) -> (bool, &'static str, String) {
        use lib::titles::Verdict;
        let v = self.inner.judge(title);
        let keep = v.keep();
        match v {
            Verdict::Picked(r) => (keep, "picked", r.to_owned()),
            Verdict::NotPicked(r) => (keep, "not picked", r.to_owned()),
            Verdict::Names(r) => (keep, "names", r.to_owned()),
            Verdict::NoRole => (keep, "none", String::new()),
        }
    }

    /// The library role a title is, if any.
    fn role_of(&self, title: &str) -> Option<String> {
        self.inner.role_of(title).map(str::to_owned)
    }
}

/// A list of words and phrases, found in a text on whole words with case ignored.
#[pyclass(frozen, module = "hiredra_library")]
struct Words {
    inner: lib::words::Words,
}

#[pymethods]
impl Words {
    #[new]
    fn new(terms: Vec<String>) -> Self {
        Words {
            inner: lib::words::Words::new(&terms),
        }
    }

    /// The listed terms found in `text`, each once, in list order.
    fn hits(&self, text: &str) -> Vec<String> {
        self.inner
            .hits(text)
            .into_iter()
            .map(str::to_owned)
            .collect()
    }

    /// The listed terms said in `text` as separate phrases (a term inside a longer one at the same place counts
    /// once, as the longer), each once, in the order first seen.
    fn distinct(&self, text: &str) -> Vec<String> {
        self.inner
            .distinct(text)
            .into_iter()
            .map(str::to_owned)
            .collect()
    }
}

/// The skill dictionary tagger, with the same rules as `hiredra/skilltag.py`.
#[pyclass(frozen, module = "hiredra_library")]
struct Tagger {
    inner: lib::skilltag::Tagger,
}

#[pymethods]
impl Tagger {
    #[new]
    fn new(path: PathBuf) -> PyResult<Self> {
        lib::skilltag::Tagger::load(&path)
            .map(|inner| Tagger { inner })
            .map_err(|e| PyOSError::new_err(e.to_string()))
    }

    /// The skill slugs `text` names, sorted.
    #[pyo3(signature = (text, category = None))]
    fn parse(&self, py: Python<'_>, text: &str, category: Option<&str>) -> Vec<String> {
        py.detach(|| self.inner.parse(text, category))
    }
}

#[pymodule]
fn hiredra_library(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Library>()?;
    m.add_class::<Roles>()?;
    m.add_class::<Words>()?;
    m.add_class::<Tagger>()
}
