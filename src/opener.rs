use std::collections::{BTreeMap, BTreeSet};

const REQUEST_KEY: &str = "zellij-url-click-request";

#[derive(Default)]
pub struct Requests {
    next: u64,
    pending: BTreeSet<u64>,
}

impl Requests {
    pub fn begin(&mut self) -> Option<BTreeMap<String, String>> {
        self.next = self.next.checked_add(1)?;
        self.pending.insert(self.next);
        Some(BTreeMap::from([(
            REQUEST_KEY.to_owned(),
            self.next.to_string(),
        )]))
    }

    // Do not retain the URL or print child output: either can contain secrets.
    pub fn finish(&mut self, context: &BTreeMap<String, String>) -> bool {
        context
            .get(REQUEST_KEY)
            .and_then(|id| id.parse().ok())
            .is_some_and(|id| self.pending.remove(&id))
    }
}

pub fn argv<'a>(executable: &'a str, url: &'a str) -> [&'a str; 2] {
    [executable, url]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn consecutive_clicks_complete_independently_out_of_order() {
        let mut requests = Requests::default();
        let first = requests.begin().unwrap();
        let second = requests.begin().unwrap();
        assert!(requests.finish(&second));
        assert!(!requests.finish(&second));
        assert!(!requests.finish(&BTreeMap::new()));
        assert!(requests.finish(&first));
        assert!(requests.pending.is_empty());
    }
}
