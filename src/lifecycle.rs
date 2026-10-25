use std::collections::HashSet;

#[derive(Default)]
pub struct Lifecycle {
    pub granted: bool,
    known: HashSet<u32>,
}

impl Lifecycle {
    // Returns only newly visible terminal IDs. Closed panes disappear from state;
    // the host destroys their highlights along with the pane.
    pub fn reconcile(&mut self, current: HashSet<u32>) -> Vec<u32> {
        if !self.granted {
            return Vec::new();
        }
        let added = current.difference(&self.known).copied().collect();
        self.known = current;
        added
    }

    pub fn contains(&self, pane: u32) -> bool {
        self.granted && self.known.contains(&pane)
    }

    pub fn deny(&mut self) -> impl Iterator<Item = u32> + '_ {
        self.granted = false;
        self.known.drain()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn panes(ids: &[u32]) -> HashSet<u32> {
        ids.iter().copied().collect()
    }

    #[test]
    fn permission_then_existing_panes_and_deltas() {
        let mut state = Lifecycle::default();
        assert!(state.reconcile(panes(&[1, 2])).is_empty());
        assert!(!state.contains(1));
        state.granted = true;
        let mut initial = state.reconcile(panes(&[1, 2]));
        initial.sort_unstable();
        assert_eq!(initial, [1, 2]);
        assert!(state.reconcile(panes(&[2, 1])).is_empty());
        assert_eq!(state.reconcile(panes(&[2, 3])), [3]);
        assert!(!state.contains(1));
        assert!(state.contains(2));
        assert_eq!(state.reconcile(panes(&[1, 3])), [1]);
    }

    #[test]
    fn denial_clears_ownership_and_blocks_clicks() {
        let mut state = Lifecycle {
            granted: true,
            ..Default::default()
        };
        state.reconcile(panes(&[7]));
        assert_eq!(state.deny().collect::<Vec<_>>(), [7]);
        assert!(!state.contains(7));
        assert!(state.reconcile(panes(&[7, 8])).is_empty());
    }
}
