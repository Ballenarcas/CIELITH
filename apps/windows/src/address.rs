use tauri::Url;

/// The origin of what the owner typed (`https://host` or `https://host:port`), or nothing if it
/// is not an address over HTTPS. `local`: also this computer, without HTTPS, to develop.
pub fn origin_of(typed: &str, local: bool) -> Option<String> {
    let text = typed.trim();
    let url = if text.contains("://") {
        Url::parse(text)
    } else {
        Url::parse(&format!("https://{text}"))
    }
    .ok()?;
    let host = url.host_str()?;
    if !url.username().is_empty() || url.password().is_some() {
        return None;
    }
    let allowed = url.scheme() == "https" || local && url.scheme() == "http" && host == "localhost";
    allowed.then(|| url.origin().ascii_serialization())
}

#[cfg(test)]
mod tests {
    use super::origin_of;

    #[test]
    fn keeps_only_the_origin() {
        let wanted = "https://server.example.ts.net";
        for typed in [
            " server.example.ts.net ",
            "HTTPS://Server.example.ts.net:443/mail?a=1#b",
        ] {
            assert_eq!(origin_of(typed, false).as_deref(), Some(wanted));
        }
        let other_port = format!("{wanted}:8443");
        assert_eq!(
            origin_of(&format!("{other_port}/"), false),
            Some(other_port)
        );
    }

    #[test]
    fn refuses_what_is_not_https() {
        for typed in [
            "",
            "   ",
            "https://",
            "http://server.example.ts.net",
            "javascript:alert(1)",
            "file:///C:/a.html",
            "http://localhost:8420",
            "https://good.example@bad.example",
        ] {
            assert_eq!(origin_of(typed, false), None, "{typed}");
        }
    }

    #[test]
    fn lets_a_developer_use_this_computer() {
        let here = "http://localhost:8420";
        assert_eq!(origin_of(here, true).as_deref(), Some(here));
        assert_eq!(origin_of("http://localhost.bad.example", true), None);
    }
}
