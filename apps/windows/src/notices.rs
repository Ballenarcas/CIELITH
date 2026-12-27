//! What waits for the owner, as Windows notices. WebView2 has no Web Push, so the app looks at
//! the server from the page itself, with the session of the page.

use std::collections::HashSet;

use serde::Deserialize;

/// Starts to look. It only reads, and the server does not count it as activity of the owner.
pub const LOOK: &str = r#"(async () => {
  const get = (path) => fetch('/api/v1' + path, { cache: 'no-store' })
  const bell = await get('/notifications?limit=20')
  if (bell.status === 401) return { signed_out: true, waiting: [] }
  if (!bell.ok) return null
  const unread = (await bell.json()).items.filter((item) => !item.read_at)
  const approvals = await get('/ai/approvals/waiting')
  const ids = approvals.ok ? (await approvals.json()).ids : []
  const waiting = [
    ...unread.map(({ id, kind }) => ({ id, kind })),
    ...ids.map((id) => ({ id, kind: 'approval' })),
  ]
  return { signed_out: false, waiting }
})().then((found) => (window.cielithFound = found), () => {})"#;

/// Takes what the last look found, once.
pub const TAKE: &str =
    "(() => { const found = window.cielithFound; window.cielithFound = null; return found })()";

#[derive(Deserialize)]
pub struct Found {
    signed_out: bool,
    waiting: Vec<Waiting>,
}

#[derive(Deserialize)]
struct Waiting {
    id: String,
    kind: String,
}

/// A title and the page it opens. The title says what kind of thing waits, never its content.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Notice(pub &'static str, pub &'static str);

const SIGNED_OUT: Notice = Notice("Sign in again to keep getting notices", "/");

fn notice(kind: &str) -> Notice {
    match kind {
        "reminder" => Notice("A reminder is due", "/"),
        "mail" => Notice("Something in your email waits for you", "/mail"),
        "approval" => Notice("A change waits for your approval", "/assistant"),
        "briefing" => Notice("Your day is ready", "/"),
        "event_soon" => Notice("An event is about to start", "/"),
        "backup" | "job_failed" => Notice("Something in CIELITH needs you", "/"),
        _ => Notice("Something waits for you", "/"),
    }
}

#[derive(Default)]
pub struct Notices {
    seen: HashSet<String>,
    looked: bool,
    signed_out: bool,
}

impl Notices {
    /// What to show now, one of each kind. With the window open, the owner already sees what was
    /// waiting when the app started, and that the session ended.
    pub fn new_in(&mut self, found: Found, open: bool) -> Vec<Notice> {
        if found.signed_out {
            let told = std::mem::replace(&mut self.signed_out, true);
            return if told || open {
                vec![]
            } else {
                vec![SIGNED_OUT]
            };
        }
        self.signed_out = false;
        let known = !std::mem::replace(&mut self.looked, true) && open;
        let mut new = vec![];
        for Waiting { id, kind } in found.waiting {
            let notice = notice(&kind);
            if self.seen.insert(id) && !known && !new.contains(&notice) {
                new.push(notice);
            }
        }
        new
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn found(waiting: &[(&str, &str)]) -> Found {
        let waiting = waiting.iter().map(|(id, kind)| Waiting {
            id: id.to_string(),
            kind: kind.to_string(),
        });
        Found {
            signed_out: false,
            waiting: waiting.collect(),
        }
    }

    #[test]
    fn shows_each_thing_once() {
        let mut notices = Notices::default();
        let one = [("1", "reminder")];
        assert_eq!(notices.new_in(found(&one), false), [notice("reminder")]);
        assert_eq!(notices.new_in(found(&one), false), []);
        let more = [("3", "mail"), ("2", "mail"), ("1", "reminder")];
        assert_eq!(notices.new_in(found(&more), false), [notice("mail")]);
        assert_eq!(notices.new_in(found(&more), true), []);
    }

    #[test]
    fn does_not_repeat_what_the_open_window_shows_at_the_start() {
        let mut notices = Notices::default();
        let one = [("1", "reminder")];
        assert_eq!(notices.new_in(found(&one), true), []);
        assert_eq!(notices.new_in(found(&one), false), []);
        let more = [("2", "approval"), ("1", "reminder")];
        assert_eq!(notices.new_in(found(&more), true), [notice("approval")]);
    }

    #[test]
    fn asks_to_sign_in_once() {
        let out = || Found {
            signed_out: true,
            waiting: vec![],
        };
        let mut notices = Notices::default();
        assert_eq!(notices.new_in(out(), false), [SIGNED_OUT]);
        assert_eq!(notices.new_in(out(), false), []);
        notices.new_in(found(&[]), false);
        assert_eq!(notices.new_in(out(), false), [SIGNED_OUT]);
    }
}
