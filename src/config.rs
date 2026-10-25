use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Config {
    pub underline: bool,
    pub italic: bool,
    pub opener: String,
}

impl Config {
    pub fn parse(values: &BTreeMap<String, String>) -> Result<Self, &'static str> {
        let mut config = Self {
            underline: true,
            italic: true,
            opener: "xdg-open".to_owned(),
        };
        for (key, value) in values {
            match key.as_str() {
                "underline" => config.underline = parse_bool(value)?,
                "italic" => config.italic = parse_bool(value)?,
                "opener" => {
                    // One executable name/path, not shell syntax or an argv
                    // string. Spaces in executable paths are intentionally not
                    // supported, making accidental command arguments an error.
                    if value.is_empty()
                        || value.starts_with('-')
                        || value.ends_with('/')
                        || value.chars().any(|c| {
                            c.is_control()
                                || c.is_whitespace()
                                || matches!(
                                    c,
                                    '\\' | '\'' | '"' | '`' | '$' | ';' | '|' | '&' | '<' | '>'
                                )
                        })
                    {
                        return Err("opener must be one executable name or path without arguments");
                    }
                    config.opener = value.clone();
                }
                _ => return Err("unknown configuration key"),
            }
        }
        Ok(config)
    }
}

fn parse_bool(value: &str) -> Result<bool, &'static str> {
    match value {
        "true" => Ok(true),
        "false" => Ok(false),
        _ => Err("boolean configuration must be true or false"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(entries: &[(&str, &str)]) -> Result<Config, &'static str> {
        Config::parse(
            &entries
                .iter()
                .map(|(key, value)| (key.to_string(), value.to_string()))
                .collect(),
        )
    }

    #[test]
    fn defaults_and_independent_overrides() {
        assert_eq!(
            parse(&[]),
            Ok(Config {
                underline: true,
                italic: true,
                opener: "xdg-open".into()
            })
        );
        assert!(!parse(&[("underline", "false")]).unwrap().underline);
        assert!(parse(&[("underline", "false")]).unwrap().italic);
        assert_eq!(
            parse(&[("italic", "false"), ("opener", "/tmp/fake-opener")]),
            Ok(Config {
                underline: true,
                italic: false,
                opener: "/tmp/fake-opener".into(),
            })
        );
        assert_eq!(
            parse(&[("opener", "fake-opener")]).unwrap().opener,
            "fake-opener"
        );
    }

    #[test]
    fn rejects_unknown_keys_and_non_boolean_values() {
        assert!(parse(&[("ctrl", "true")]).is_err());
        for value in ["", "TRUE", "yes", "1", "false "] {
            assert!(parse(&[("underline", value)]).is_err());
            assert!(parse(&[("italic", value)]).is_err());
        }
    }

    #[test]
    fn rejects_command_strings_and_invalid_executables() {
        for value in [
            "",
            " ",
            "xdg-open --flag",
            "sh -c",
            "\"xdg-open\"",
            "open;id",
            "open|id",
            "open&",
            "$OPEN",
            "`open`",
            "-open",
            "/tmp/",
            "open\n",
            "open\0",
            "open\\file",
        ] {
            assert!(parse(&[("opener", value)]).is_err(), "accepted {value:?}");
        }
    }
}
