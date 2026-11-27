//! Candidate boundaries are intentionally conservative, not a general URI lexer.

/// The host uses capture 1 for both the highlight and click payload. Quotes,
/// angle brackets and common prose separators delimit candidates. Brackets in
/// authority are limited to IPv6 literals; paths match up to two levels of
/// balanced parentheses so enclosing `)` and trailing `. : ! ?` are excluded
/// from hover highlights instead of only trimmed on click.
/// Literal commas/semicolons in URLs must be percent-encoded with this policy.
/// Keep malformed ports, backslashes and `...`/`…` truncation markers in the
/// candidate so validation rejects them rather than opening a valid prefix.
/// ASCII scheme classes avoid the host's disabled unicode-case feature.
/// No lookaround/backreferences: this is compiled by the host's Rust regex.
pub const URL_PATTERN: &str = concat!(
    r#"([hH][tT][tT][pP][sS]?://"#,
    r#"(?:"#,
    // Authority followed by path/query/fragment (allows FQDN trailing `.` before `/`).
    r#"(?:\[[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]+\][^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]*|[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]+)"#,
    r#"(?:[/?#](?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]|\((?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]|\([^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]*\))*\))*(?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;.:!?，；。！？、（）“”‘’]|\((?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]|\([^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]*\))*\))|[/#])"#,
    r#"|"#,
    // Authority-only URL without trailing prose punctuation `. : ! ?`.
    r#"(?:\[[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]+\](?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]*[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#.:!?，；。！？、（）“”‘’])?|[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#，；。！？、（）“”‘’]*[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;/?#.:!?，；。！？、（）“”‘’])"#,
    r#")"#,
    // Keep explicit truncation markers attached so `prepare_url` rejects them
    // instead of opening a truncated prefix.
    r#"(?:[.:!?]*\.{3}|\((?:[^\s\x00-\x1f\x7f-\x9f<>"'`\[\]{}(),;，；。！？、（）“”‘’]|\()*(?:\.{3}|…))?"#,
    r#")"#,
);

const MAX_URL_BYTES: usize = 8192;

/// Return a slice of the displayed spelling, never the parser's normalized URL.
/// Terminal prose punctuation is ambiguous: strip `. , ; : ! ?`, and only
/// unmatched closing parentheses. Truncation markers anywhere are rejected
/// *before* trimming, including three literal dots (even in otherwise valid URLs).
/// Encoded dots/ellipsis are not decoded or interpreted as truncation markers.
pub fn prepare_url(candidate: &str) -> Result<&str, &'static str> {
    if candidate.len() > MAX_URL_BYTES {
        return Err("URL exceeds byte limit");
    }
    if candidate
        .chars()
        .any(|c| c.is_control() || c.is_whitespace() || c == '\\')
    {
        return Err("URL contains forbidden characters");
    }
    if candidate.contains('…') || candidate.contains("...") {
        return Err("URL contains a truncation marker");
    }
    let bytes = candidate.as_bytes();
    for (i, byte) in bytes.iter().enumerate() {
        if *byte == b'%'
            && (i + 2 >= bytes.len()
                || !bytes[i + 1].is_ascii_hexdigit()
                || !bytes[i + 2].is_ascii_hexdigit())
        {
            return Err("URL contains an invalid percent escape");
        }
    }

    let mut cleaned = candidate;
    let opens = candidate.bytes().filter(|b| *b == b'(').count();
    let mut closes = candidate.bytes().filter(|b| *b == b')').count();
    loop {
        let Some(last) = cleaned.as_bytes().last().copied() else {
            return Err("URL is empty");
        };
        match last {
            b'.' | b',' | b';' | b':' | b'!' | b'?' => {
                cleaned = &cleaned[..cleaned.len() - 1];
            }
            b')' if closes > opens => {
                closes -= 1;
                cleaned = &cleaned[..cleaned.len() - 1];
            }
            _ => break,
        }
    }
    // Require the literal authority separator: the WHATWG parser otherwise
    // repairs inputs such as `https:example.com` and `https:///example.com`.
    let Some((scheme, remainder)) = cleaned.split_once("://") else {
        return Err("URL requires an absolute HTTP(S) authority");
    };
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return Err("URL scheme is unsupported");
    }
    let authority = remainder.split(['/', '?', '#']).next().unwrap_or_default();
    // Userinfo is deliberately unsupported: it obscures the actual host, and
    // rejecting it also prevents the parser from repairing malformed authority.
    if authority.is_empty() || authority.contains('@') || authority.contains('%') {
        return Err("URL authority is invalid");
    }
    let parsed = url::Url::parse(cleaned).map_err(|_| "URL is invalid")?;
    if parsed.host_str().is_none_or(str::is_empty) {
        return Err("URL host is empty");
    }
    // Reject legacy numeric IPv4 shorthand (for example `127.1`, octal,
    // hexadecimal, or integer hosts), which the parser silently expands.
    if let Some(url::Host::Ipv4(address)) = parsed.host() {
        let displayed_host = authority.split(':').next().unwrap_or_default();
        if displayed_host.parse::<std::net::Ipv4Addr>() != Ok(address) {
            return Err("URL contains a noncanonical IPv4 authority");
        }
    }
    // Keep the original case, Unicode, percent escapes, query, and fragment.
    // The parser is used only for validation, never for the outgoing argument.
    Ok(cleaned)
}

#[cfg(test)]
mod tests {
    use super::*;
    use regex::Regex;

    #[test]
    fn preserves_displayed_spelling() {
        for input in [
            "https://example.com",
            "HTTPS://Example.COM/路径/🙂?x=1&y=%2f#Part",
            "http://localhost:8080/a",
            "http://127.0.0.1/a",
            "http://[::1]:8080/a",
            "https://example.com/a%20b",
            "https://example.com/?next=https://other.test/a",
            "https://en.wikipedia.org/wiki/Function_(mathematics)",
        ] {
            assert_eq!(prepare_url(input), Ok(input));
        }
    }

    #[test]
    fn trims_only_documented_suffixes() {
        for (input, expected) in [
            ("https://example.com/a).", "https://example.com/a"),
            ("https://example.com/a(b)).", "https://example.com/a(b)"),
            ("https://example.com/a(b)", "https://example.com/a(b)"),
            ("https://example.com/a?!", "https://example.com/a"),
            (
                "https://example.com/a?x=a,b;c!d",
                "https://example.com/a?x=a,b;c!d",
            ),
        ] {
            assert_eq!(prepare_url(input), Ok(expected));
        }
    }

    #[test]
    fn rejects_invalid_or_repaired_inputs() {
        for input in [
            "",
            "ftp://example.com",
            "https:example.com",
            "https:///example.com",
            "https://",
            "https://?x=1",
            "https://example.com:bad/a",
            "https://user@example.com",
            "https://%65xample.com",
            "https://[::1",
            "http://127.1/a",
            "http://0x7f000001/a",
            "http://2130706433/a",
            "https://example.com/a b",
            "https://example.com/\n",
            "https://example.com/\0",
            "https://example.com/\u{a0}",
            "https://example.com/\\a",
            "https://example.com/%",
            "https://example.com/%2",
            "https://example.com/%zz",
            "https://example.com/a…",
            "https://example.com/a...",
            "https://example.com/.../b",
        ] {
            assert!(prepare_url(input).is_err(), "accepted {input:?}");
        }
    }

    #[test]
    fn rejects_malformed_candidates_without_opening_valid_prefixes() {
        let regex = Regex::new(URL_PATTERN).unwrap();
        for text in [
            "https://example.com:bad/a",
            r"https://example.com/a\b",
            r"https://example.com\@other.test/a",
            "https://example.com/truncated...",
            "https://example.com/truncated…",
            "(https://example.com/truncated...)",
            "https://example.com...",
            "https://example.com/?...",
            "https://en.wikipedia.org/wiki/Function_(mathem...",
            "https://en.wikipedia.org/wiki/Function_(mathem…",
        ] {
            let matches: Vec<_> = regex.captures_iter(text).collect();
            assert!(!matches.is_empty(), "expected candidate match for {text:?}");
            for captures in matches {
                assert!(
                    prepare_url(&captures[1]).is_err(),
                    "accepted prefix {:?}",
                    &captures[1]
                );
            }
        }
    }

    #[test]
    fn enforces_byte_limit_before_trimming() {
        let prefix = "https://example.com/";
        let exact = format!("{prefix}{}", "a".repeat(MAX_URL_BYTES - prefix.len()));
        assert_eq!(prepare_url(&exact), Ok(exact.as_str()));
        assert!(prepare_url(&format!("{exact}.")).is_err());
        assert!(prepare_url(&format!("{exact}🙂")).is_err());
    }

    #[test]
    fn respects_cjk_prose_boundaries() {
        let regex = Regex::new(URL_PATTERN).unwrap();
        let text =
            "中文🙂(https://example.com/路径)、<https://example.com/b>。“https://example.com/中文”";
        let targets: Vec<_> = regex
            .captures_iter(text)
            .map(|c| prepare_url(c.get(1).unwrap().as_str()).unwrap())
            .collect();
        assert_eq!(
            targets,
            [
                "https://example.com/路径",
                "https://example.com/b",
                "https://example.com/中文"
            ]
        );
    }

    #[test]
    fn captures_host_compatible_ranges() {
        let regex = Regex::new(URL_PATTERN).unwrap();
        assert_eq!(regex.captures_len(), 2);
        let text = "中文🙂 <HTTPS://example.com/路径> http://[::1]:80/a,https://localhost/b;https://example.com/c";
        let captures: Vec<_> = regex
            .captures_iter(text)
            .map(|c| {
                let whole = c.get(1).unwrap();
                assert_eq!(&text[whole.range()], whole.as_str());
                whole.as_str()
            })
            .collect();
        assert_eq!(
            captures,
            [
                "HTTPS://example.com/路径",
                "http://[::1]:80/a",
                "https://localhost/b",
                "https://example.com/c"
            ]
        );
        for (text, expected) in [
            ("(https://example.com)", "https://example.com"),
            ("(https://example.com/)", "https://example.com/"),
            ("(https://example.com/a)", "https://example.com/a"),
            ("[label](https://example.com/a)", "https://example.com/a"),
            (
                "[链接](https://example.com/markdown?q=1#part)",
                "https://example.com/markdown?q=1#part",
            ),
            ("\"https://example.com/a\"", "https://example.com/a"),
            ("[https://example.com]", "https://example.com"),
            ("[http://[::1]:8080]", "http://[::1]:8080"),
            ("https://example.com.", "https://example.com"),
            ("https://example.com./a", "https://example.com./a"),
            ("https://example.com/a.", "https://example.com/a"),
            ("https://example.com/a:", "https://example.com/a"),
            ("https://example.com/a!", "https://example.com/a"),
            ("https://example.com/a?", "https://example.com/a"),
            ("https://example.com/?", "https://example.com/"),
            ("(https://example.com/a.)", "https://example.com/a"),
            (
                "https://en.wikipedia.org/wiki/Function_(mathematics)",
                "https://en.wikipedia.org/wiki/Function_(mathematics)",
            ),
            (
                "(https://en.wikipedia.org/wiki/Function_(mathematics))",
                "https://en.wikipedia.org/wiki/Function_(mathematics)",
            ),
            (
                "(https://example.com/a(b(c)d)).",
                "https://example.com/a(b(c)d)",
            ),
            (
                "https://example.com/path?literal=$(echo_NOT_EXECUTED)&x=1",
                "https://example.com/path?literal=$(echo_NOT_EXECUTED)&x=1",
            ),
        ] {
            let matched = regex
                .captures(text)
                .unwrap_or_else(|| panic!("no match for {text:?}"));
            assert_eq!(
                &matched[1], expected,
                "highlight range mismatch for {text:?}"
            );
            assert_eq!(prepare_url(&matched[1]), Ok(expected));
        }
    }
}
