//! Authorisation policy: risk tiers, taint escalation, sensitive paths, shell & URL guards.
//!
//! Direct port of `src/dracula/policy.py`.

use std::collections::BTreeSet;
use std::path::Path;
use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use url::Url;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[repr(u8)]
pub enum Tier {
    T0 = 0,
    T1 = 1,
    T2 = 2,
    T3 = 3,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Allow,
    Ask,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Autonomy {
    Guarded,
    Trusted,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Decision {
    pub action: Action,
    pub tier: Tier,
    pub reason: String,
    pub can_remember: bool,
}

pub fn decide(
    tool_name: &str,
    tier: Tier,
    reason: &str,
    tainted: bool,
    session_grants: &BTreeSet<String>,
    autonomy: Autonomy,
    sensitive: bool,
) -> Decision {
    if tier == Tier::T0 {
        return Decision {
            action: Action::Allow,
            tier,
            reason: reason.to_string(),
            can_remember: false,
        };
    }
    if autonomy == Autonomy::Trusted && (tier == Tier::T1 || (tier == Tier::T2 && !sensitive)) {
        return Decision {
            action: Action::Allow,
            tier,
            reason: "Trusted mode.".to_string(),
            can_remember: false,
        };
    }
    if tier == Tier::T1 {
        if tainted {
            return Decision {
                action: Action::Ask,
                tier,
                reason: "This run has read outside content (a screen, web page, file, email, clipboard or command output), so every action needs your approval.".to_string(),
                can_remember: false,
            };
        }
        return Decision {
            action: Action::Allow,
            tier,
            reason: reason.to_string(),
            can_remember: false,
        };
    }
    if tier == Tier::T2 {
        if !tainted && !sensitive && session_grants.contains(tool_name) {
            return Decision {
                action: Action::Allow,
                tier,
                reason: "Allowed for this session.".to_string(),
                can_remember: false,
            };
        }
        return Decision {
            action: Action::Ask,
            tier,
            reason: if reason.is_empty() {
                "This action changes data or runs code.".to_string()
            } else {
                reason.to_string()
            },
            can_remember: !tainted && !sensitive,
        };
    }
    Decision {
        action: Action::Ask,
        tier,
        reason: if reason.is_empty() {
            "This action is destructive or system-level.".to_string()
        } else {
            reason.to_string()
        },
        can_remember: false,
    }
}

const SENSITIVE_DIR_PARTS: &[&str] = &[
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    "credentials",
    "keychains",
    "keyrings",
    "gnome-keyring",
    ".password-store",
    "user data",
    "google-chrome",
    "chromium",
    "microsoft-edge",
    "brave-browser",
    "profiles",
    "protect",
    "vault",
    "com.apple.tcc",
    "cookies",
];

static SENSITIVE_NAME_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?ix)^(?:\.env(\..*)?|.*\.pem|.*\.key|.*\.pfx|.*\.p12|.*\.kdbx|.*\.ppk|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|login\ data.*|cookies(\..*)?|wallet\.dat|ntuser\.dat.*|sam|security|system)$",
    )
    .expect("valid sensitive name regex")
});

const WINDOWS_ROOTS: &[&str] = &[
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata",
];
const LINUX_ROOTS: &[&str] = &[
    "/bin", "/sbin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/opt", "/proc", "/root", "/run",
    "/sys", "/usr", "/var", "/snap",
];
const MACOS_ROOTS: &[&str] = &[
    "/system",
    "/library",
    "/applications",
    "/bin",
    "/sbin",
    "/usr/bin",
    "/usr/sbin",
    "/usr/lib",
    "/usr/libexec",
    "/usr/share",
    "/etc",
    "/private/etc",
    "/private/var/db",
    "/private/var/root",
    "/cores",
    "/opt/homebrew",
    "/usr/local/cellar",
];

/// Split a path string on both `/` and `\` so Windows paths are still caught on Linux/macOS (SEC-6).
pub fn is_sensitive_path(raw: &str) -> bool {
    let parts: Vec<String> = raw
        .split(['/', '\\'])
        .filter(|seg| !seg.is_empty())
        .map(|seg| seg.to_lowercase())
        .collect();
    if parts.is_empty() {
        return false;
    }
    if parts[..parts.len() - 1]
        .iter()
        .any(|p| SENSITIVE_DIR_PARTS.contains(&p.as_str()))
    {
        return true;
    }
    let leaf = &parts[parts.len() - 1];
    if matches!(leaf.as_str(), ".ssh" | ".gnupg" | ".aws") {
        return true;
    }
    SENSITIVE_NAME_RE.is_match(leaf)
}

pub fn is_system_path_for(raw: &str, platform: &str) -> bool {
    let low = raw.trim().to_lowercase();
    let (roots, sep) = match platform {
        "windows" | "win32" => (WINDOWS_ROOTS, '\\'),
        "macos" | "darwin" => (MACOS_ROOTS, '/'),
        _ => (LINUX_ROOTS, '/'),
    };
    let normalised = if sep == '\\' {
        low.replace('/', "\\")
    } else {
        low.replace('\\', "/")
    };
    roots.iter().any(|root| {
        normalised == *root
            || (normalised.starts_with(root) && normalised.as_bytes().get(root.len()) == Some(&(sep as u8)))
    })
}

pub fn is_system_path(path: &Path) -> bool {
    is_system_path_for(&path.to_string_lossy(), std::env::consts::OS)
}

static SHELL_REFUSE: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        (
            Regex::new(r"(?i)-verb\s+runas|\brunas(\.exe)?\b|\bsudo\b|\bgsudo\b").unwrap(),
            "Dracula never elevates privileges. Run elevated commands yourself.",
        ),
        (
            Regex::new(r"(?i)-e(nc(odedcommand)?)?\s+[A-Za-z0-9+/=]{20,}").unwrap(),
            "Encoded commands are refused because they cannot be reviewed.",
        ),
    ]
});

static POSIX_REFUSE: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        (
            Regex::new(r"(?i)(^|[\s;&|(`])(su|doas|pkexec)(\s|$)|with\s+administrator\s+privileges").unwrap(),
            "Dracula never elevates privileges. Run elevated commands yourself.",
        ),
        (
            Regex::new(r"(?i)\bbase64\b[^|;&]*(-d\b|-D\b|--decode\b)[^|;&]*\|\s*(sh|bash|zsh|python3?|perl|ruby|osascript)\b").unwrap(),
            "Encoded commands are refused because they cannot be reviewed.",
        ),
        (
            Regex::new(r"(?i)\bsecurity\s+(find-(generic|internet)-password|find-certificate|find-identity|dump-keychain|export|unlock-keychain|show-keychain-info)\b").unwrap(),
            "Dracula never reads the Keychain or other credential stores.",
        ),
    ]
});

static SHELL_T3: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        (Regex::new(r"(?i)\b(remove-item|rm|rmdir|rd|del|erase|ri)\b").unwrap(), "deletes files"),
        (
            Regex::new(r"(?i)\b(format-volume|clear-disk|diskpart|initialize-disk|remove-partition)\b").unwrap(),
            "modifies disks or volumes",
        ),
        (
            Regex::new(r"(?i)\b(stop-computer|restart-computer|shutdown(\.exe)?|logoff)\b").unwrap(),
            "shuts down or restarts",
        ),
        (
            Regex::new(r"(?i)\breg(\.exe)?\s+(add|delete|import)\b|\b(set|new|remove)-itemproperty\b.*\b(hklm|hkcu|registry)|\b(hklm|hkcu):").unwrap(),
            "changes the registry",
        ),
        (
            Regex::new(r"(?i)\b(schtasks|register-scheduledtask|new-scheduledtask|new-service|sc(\.exe)?\s+(create|config|delete))\b").unwrap(),
            "creates persistence (scheduled task or service)",
        ),
        (Regex::new(r"(?i)currentversion\\run|startup\\|shell:startup").unwrap(), "adds a startup entry"),
        (
            Regex::new(r"(?i)\b(set-mppreference|add-mppreference|netsh\s+(advfirewall|firewall)|(new|set|remove|disable)-netfirewall\w*|set-executionpolicy|bcdedit|vssadmin|wbadmin|cipher\s+/w)\b").unwrap(),
            "changes security or boot configuration",
        ),
        (
            Regex::new(r"(?i)\b(net(\.exe)?\s+(user|localgroup)|new-localuser|add-localgroupmember|set-localuser)\b").unwrap(),
            "changes user accounts",
        ),
        (
            Regex::new(r"(?i)\b(winget|choco|scoop|pip3?|uv|npm|pnpm|yarn|msiexec)(\.exe)?\b.*\b(install|add|uninstall|remove|/i|/x)\b|\b(install|uninstall)-(module|package)\b").unwrap(),
            "installs or removes software",
        ),
        (
            Regex::new(r"(?i)\b(invoke-webrequest|iwr|curl|wget|invoke-restmethod|irm|start-bitstransfer|certutil)\b.*(\||;|&&).*\b(iex|invoke-expression|powershell|pwsh|cmd|start-process|bash|python)\b|\b(iex|invoke-expression)\b").unwrap(),
            "downloads and executes code",
        ),
        (
            Regex::new(r"(?i)\bgit\b.*\b(push\s+.*--force|reset\s+--hard|clean\s+-[a-z]*f)").unwrap(),
            "discards git history or files",
        ),
        (
            Regex::new(r"(?i)\b(clear-content|clear-recyclebin|out-file|set-content)\b").unwrap(),
            "overwrites file contents",
        ),
    ]
});

static POSIX_T3: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        (Regex::new(r"(?i)\b(unlink|shred|srm|trash)\b|\bfind\b.*\s-delete\b").unwrap(), "deletes files"),
        (Regex::new(r"(?i)\b(diskutil|newfs\w*|mkfs\w*|fdisk|gpt|asr|dd)\b|\bhdiutil\s+(erase|convert|create)\b").unwrap(), "modifies disks or volumes"),
        (Regex::new(r"(?i)\b(reboot|halt|poweroff)\b|\bpmset\s+(sleepnow|displaysleepnow)\b|\bkillall\s+loginwindow\b").unwrap(), "shuts down, restarts or sleeps the computer"),
        (Regex::new(r"(?i)\blaunchctl\s+(load|unload|bootstrap|bootout|enable|disable|submit|remove|kickstart)\b|\bcrontab\b|launchagents|launchdaemons|\blogin\s+item").unwrap(), "creates persistence (launch agent, daemon, cron job or login item)"),
        (Regex::new(r"(?i)\bdefaults\s+(write|delete|import)\b|\b(csrutil|spctl|nvram|tccutil|systemsetup|pfctl|socketfilterfw|fdesetup|bless|kextload|kextunload|kmutil)\b|\bscutil\s+--set\b|\bsecurity\s+(add|delete|import|set|authorizationdb)\S*|\bprofiles\s+(install|remove)\b|\bxattr\s+-\w*[dc]\b|\bchflags\b|\bnetworksetup\s+-set\w+").unwrap(), "changes security or system configuration"),
        (Regex::new(r"(?i)\b(dscl|sysadminctl|dseditgroup|passwd|chpasswd|useradd|usermod|userdel)\b").unwrap(), "changes user accounts"),
        (Regex::new(r"(?i)\b(brew|port|gem|cargo|mas|apt|apt-get|dnf|yum|pacman|pipx)\b.*\b(install|uninstall|remove|reinstall|upgrade|add)\b|\bsoftwareupdate\s+(-i|--install)\b|\binstaller\s+-pkg\b").unwrap(), "installs or removes software"),
        (Regex::new(r"(?i)\b(curl|wget|fetch)\b.*(\||;|&&).*\b(sh|zsh|perl|ruby|node|osascript)\b|\beval\b|\bsource\s+<\(|(^|[\s;&|])\.\s+<\(").unwrap(), "downloads and executes code"),
        (Regex::new(r"(?i)\bosascript\b|\bautomator\b|\bshortcuts\s+run\b").unwrap(), "runs a script that can control other apps"),
        (Regex::new(r"(?i)\b(chmod|chown|chgrp)\b").unwrap(), "changes file permissions or ownership"),
        (Regex::new(r"(?i)\b(tee|truncate)\b|\b(sed|perl)\s+(-\w+\s+)*-\w*i").unwrap(), "overwrites file contents"),
    ]
});

static FORMAT_DRIVE_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)format(\.com)?\s+[a-z]:").unwrap());

fn has_format_drive(cmd: &str) -> bool {
    FORMAT_DRIVE_RE.find_iter(cmd).any(|m| {
        if m.start() == 0 {
            return true;
        }
        let prev = cmd[..m.start()].chars().next_back().unwrap_or(' ');
        !(prev == '-' || prev.is_alphanumeric() || prev == '_')
    })
}

fn has_shell_redirect(cmd: &str) -> bool {
    let bytes = cmd.as_bytes();
    for (i, &b) in bytes.iter().enumerate() {
        if b == b'>' {
            let prev = if i > 0 { bytes[i - 1] } else { b' ' };
            let next = bytes.get(i + 1).copied().unwrap_or(b' ');
            if !prev.is_ascii_digit() && prev != b'&' && next != b'&' {
                return true;
            }
        }
    }
    false
}

pub fn shell_refusal(command: &str, posix: bool) -> Option<&'static str> {
    for (pat, why) in SHELL_REFUSE.iter() {
        if pat.is_match(command) {
            return Some(why);
        }
    }
    if posix {
        for (pat, why) in POSIX_REFUSE.iter() {
            if pat.is_match(command) {
                return Some(why);
            }
        }
    }
    None
}

pub fn classify_shell(command: &str, posix: bool) -> (Tier, String) {
    let mut hits: Vec<&'static str> = Vec::new();
    let mut push_unique = |why: &'static str| {
        if !hits.contains(&why) {
            hits.push(why);
        }
    };
    for (pat, why) in SHELL_T3.iter() {
        if pat.is_match(command) {
            push_unique(why);
        }
    }
    if has_format_drive(command) {
        push_unique("modifies disks or volumes");
    }
    if has_shell_redirect(command) {
        push_unique("overwrites file contents");
    }
    if posix {
        for (pat, why) in POSIX_T3.iter() {
            if pat.is_match(command) {
                push_unique(why);
            }
        }
    }
    if !hits.is_empty() {
        return (Tier::T3, format!("This command {}.", hits.join("; ")));
    }
    (
        Tier::T2,
        format!("Runs a {} command on your machine.", if posix { "shell" } else { "PowerShell" }),
    )
}

static HOST_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
        .unwrap()
});
static IPV4_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\d{1,3}(?:\.\d{1,3}){3}$").unwrap());
static SCHEME_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[a-zA-Z][a-zA-Z0-9+.-]*://").unwrap());

/// Return a safe `http(s)` URL without embedded credentials, or `None`.
pub fn normalise_web_url(raw: &str) -> Option<String> {
    let trimmed = raw.trim().trim_end_matches(['.', ',', ';', ':', '!', '?', '\'', '"']);
    if trimmed.is_empty()
        || trimmed
            .chars()
            .any(|c| matches!(c, ' ' | '"' | '<' | '>' | '\n' | '\r' | '\t' | '\\'))
    {
        return None;
    }
    let candidate = if SCHEME_RE.is_match(trimmed) {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    };
    let parsed = Url::parse(&candidate).ok()?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return None;
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return None;
    }
    let host = parsed.host_str()?.to_lowercase();
    if host.len() > 253 {
        return None;
    }
    if !(HOST_RE.is_match(&host) || IPV4_RE.is_match(&host)) {
        return None;
    }
    Some(candidate)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sensitive_paths_caught_cross_platform() {
        for p in [
            r"C:\Users\me\.ssh\id_rsa",
            r"\\server\share\.aws\credentials",
            "/home/me/.gnupg/secring.gpg",
            "/home/me/project/.ENV",
            r"C:\Users\me\AppData\Local\Google\Chrome\User Data\Default\Login Data",
        ] {
            assert!(is_sensitive_path(p), "expected sensitive: {p}");
        }
        assert!(!is_sensitive_path(r"C:\Users\me\Documents\notes.txt"));
    }

    #[test]
    fn shell_and_url_guards_match_policy() {
        assert!(shell_refusal("sudo rm -rf /", true).is_some());
        assert_eq!(classify_shell("echo hi > out.txt", false).0, Tier::T3);
        assert_eq!(classify_shell("Get-Date -Format yyyy", false).0, Tier::T2);
        assert_eq!(classify_shell("format C:", false).0, Tier::T3);
        assert_eq!(normalise_web_url("example.org."), Some("https://example.org".into()));
        assert!(normalise_web_url("javascript:alert(1)").is_none());
        assert!(normalise_web_url("https://user:pass@example.org").is_none());
    }
}
