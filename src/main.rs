mod config;
mod lifecycle;
mod opener;
mod url;

use std::collections::{BTreeMap, HashSet};
use zellij_tile::prelude::*;

use config::Config;
use lifecycle::Lifecycle;

const OWNER_KEY: &str = "zellij-url-click-owner";

#[derive(Default)]
struct State {
    config: Option<Config>,
    lifecycle: Lifecycle,
    pending_panes: Option<PaneManifest>,
    owner: String,
    requests: opener::Requests,
}

register_plugin!(State);

impl ZellijPlugin for State {
    fn load(&mut self, configuration: BTreeMap<String, String>) {
        match Config::parse(&configuration) {
            Ok(config) => self.config = Some(config),
            Err(reason) => {
                eprintln!("zellij-url-click: disabled: {reason}");
                return;
            }
        }
        let version = get_zellij_version();
        if version != "0.45.1" {
            eprintln!("zellij-url-click: host is not the verified 0.45.1 baseline");
        }
        self.owner = get_plugin_ids().plugin_id.to_string();
        subscribe(&[
            EventType::PermissionRequestResult,
            EventType::PaneUpdate,
            EventType::HighlightClicked,
            EventType::RunCommandResult,
        ]);
        request_permission(&[
            PermissionType::ReadApplicationState,
            PermissionType::ChangeApplicationState,
            PermissionType::RunCommands,
        ]);
    }

    fn update(&mut self, event: Event) -> bool {
        if self.config.is_none() {
            return false;
        }
        match event {
            Event::PermissionRequestResult(PermissionStatus::Granted)
                if !self.lifecycle.granted =>
            {
                self.lifecycle.granted = true;
                // Cached PaneUpdate can precede the grant callback during replay.
                // Retain it rather than depending on another pane mutation.
                if let Some(manifest) = self.pending_panes.take() {
                    self.panes(manifest);
                    return false;
                }
                match get_session_list() {
                    Ok(snapshot) => {
                        if let Some(session) = snapshot
                            .live_sessions
                            .into_iter()
                            .find(|s| s.is_current_session)
                        {
                            self.panes(session.panes);
                        } else {
                            eprintln!("zellij-url-click: initial pane snapshot unavailable; awaiting PaneUpdate");
                        }
                    }
                    Err(_) => eprintln!(
                        "zellij-url-click: cannot query initial panes; awaiting PaneUpdate"
                    ),
                }
            }
            Event::PermissionRequestResult(PermissionStatus::Denied) => {
                self.pending_panes = None;
                for id in self.lifecycle.deny() {
                    clear_pane_highlights(PaneId::Terminal(id));
                }
                eprintln!("zellij-url-click: permission denied; disabled until plugin reload");
            }
            Event::PaneUpdate(manifest) => {
                if self.lifecycle.granted {
                    self.panes(manifest);
                } else {
                    self.pending_panes = Some(manifest);
                }
            }
            Event::HighlightClicked {
                pane_id: PaneId::Terminal(id),
                pattern,
                matched_string,
                context,
            } if self.lifecycle.contains(id)
                && pattern == url::URL_PATTERN
                && context.get(OWNER_KEY) == Some(&self.owner) =>
            {
                match url::prepare_url(&matched_string) {
                    Ok(target) => {
                        if let Some(context) = self.requests.begin() {
                            let config = self.config.as_ref().unwrap();
                            run_command(&opener::argv(&config.opener, target), context);
                        }
                    }
                    Err(reason) => eprintln!("zellij-url-click: ignored link: {reason}"),
                }
            }
            Event::RunCommandResult(status, _stdout, _stderr, context)
                if self.requests.finish(&context) && status != Some(0) =>
            {
                match status {
                    Some(code) => eprintln!("zellij-url-click: opener failed (exit {code}); check executable, desktop environment and RunCommands permission"),
                    None => eprintln!("zellij-url-click: opener terminated without exit status"),
                }
            }
            _ => {}
        }
        false // No plugin UI, timers, terminal output subscription or repaint.
    }
}

impl State {
    fn panes(&mut self, manifest: PaneManifest) {
        if !self.lifecycle.granted {
            return;
        }
        let current: HashSet<u32> = manifest
            .panes
            .values()
            .flatten()
            .filter(|pane| !pane.is_plugin)
            .map(|pane| pane.id)
            .collect();
        for id in self.lifecycle.reconcile(current) {
            let config = self.config.as_ref().unwrap();
            set_pane_regex_highlights(
                PaneId::Terminal(id),
                vec![RegexHighlight {
                    pattern: url::URL_PATTERN.to_owned(),
                    style: HighlightStyle::None,
                    layer: HighlightLayer::Hint,
                    context: BTreeMap::from([(OWNER_KEY.to_owned(), self.owner.clone())]),
                    on_hover: true,
                    bold: false,
                    italic: config.italic,
                    underline: config.underline,
                    tooltip_text: None,
                }],
            );
        }
    }
}
