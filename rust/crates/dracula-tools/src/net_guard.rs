//! Centralized SSRF protection, DNS validation, IP checks, and redirect validation (R0.1 port).
//!
//! Blocks non-canonical IPv4 (`0x7f000001`, `2130706433`, `127.1`, `0177.0.0.1`), IPv6
//! loopback/link-local/ULA/mapped/NAT64 (`::1`, `::ffff:127.0.0.1`, `64:ff9b::/96`),
//! trailing-dot localhost tricks, cloud metadata (`169.254.169.254`, `100.64.0.0/10`),
//! embedded userinfo, and unsafe HTTP redirects into private networks.

use std::net::{IpAddr, Ipv4Addr, ToSocketAddrs};
use std::time::Duration;

use reqwest::redirect::Policy;
use reqwest::Client;
use thiserror::Error;
use url::Url;

const MAX_REDIRECTS: usize = 5;
const BLOCKED_HOSTS: &[&str] = &[
    "localhost",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
    "instance-data",
];
const BLOCKED_SUFFIXES: &[&str] = &[".localhost", ".local", ".internal"];

#[derive(Debug, Clone, Error, PartialEq, Eq)]
#[error("{0}")]
pub struct NetGuardError(pub String);

fn is_public_ipv4(ip: Ipv4Addr) -> bool {
    let o = ip.octets();
    let is_cgnat = o[0] == 100 && (o[1] & 0b1100_0000) == 64;
    let is_benchmark = o[0] == 198 && (o[1] == 18 || o[1] == 19);
    let is_test_net = (o[0] == 192 && o[1] == 0 && o[2] == 2)
        || (o[0] == 198 && o[1] == 51 && o[2] == 100)
        || (o[0] == 203 && o[1] == 0 && o[2] == 113);
    !(ip.is_private()
        || ip.is_loopback()
        || ip.is_link_local()
        || ip.is_multicast()
        || ip.is_broadcast()
        || ip.is_unspecified()
        || ip.is_documentation()
        || is_cgnat
        || is_benchmark
        || is_test_net
        || o[0] == 0
        || o[0] >= 240)
}

pub fn validate_public_ip(ip: IpAddr) -> Result<IpAddr, NetGuardError> {
    match ip {
        IpAddr::V4(v4) => {
            if is_public_ipv4(v4) {
                Ok(ip)
            } else {
                Err(NetGuardError(format!("Refused non-public IPv4 address: {v4}")))
            }
        }
        IpAddr::V6(v6) => {
            let seg = v6.segments();
            // NAT64 well-known prefix 64:ff9b::/96 or local-use 64:ff9b:1::/48.
            let is_nat64 = (seg[0] == 0x0064 && seg[1] == 0xff9b && seg[2] == 0 && seg[3] == 0 && seg[4] == 0 && seg[5] == 0)
                || (seg[0] == 0x0064 && seg[1] == 0xff9b && seg[2] == 1);
            if is_nat64 {
                let bytes = v6.octets();
                let embedded = Ipv4Addr::new(bytes[12], bytes[13], bytes[14], bytes[15]);
                validate_public_ip(IpAddr::V4(embedded))?;
                return Ok(ip);
            }
            if let Some(mapped) = v6.to_ipv4_mapped() {
                validate_public_ip(IpAddr::V4(mapped))?;
                return Ok(ip);
            }
            let is_unique_local = (seg[0] & 0xfe00) == 0xfc00;
            let is_link_local = (seg[0] & 0xffc0) == 0xfe80;
            let is_site_local = (seg[0] & 0xffc0) == 0xfec0;
            let is_doc = seg[0] == 0x2001 && seg[1] == 0x0db8;
            if v6.is_loopback()
                || v6.is_unspecified()
                || v6.is_multicast()
                || is_unique_local
                || is_link_local
                || is_site_local
                || is_doc
            {
                return Err(NetGuardError(format!("Refused non-public IPv6 address: {v6}")));
            }
            // Reject 6to4 (2002::/16) wrapping private IPv4.
            if seg[0] == 0x2002 {
                let b = v6.octets();
                validate_public_ip(IpAddr::V4(Ipv4Addr::new(b[2], b[3], b[4], b[5])))?;
            }
            // Reject Teredo (2001:0000::/32).
            if seg[0] == 0x2001 && seg[1] == 0x0000 {
                return Err(NetGuardError(format!("Refused Teredo IPv6 address: {v6}")));
            }
            Ok(ip)
        }
    }
}

fn is_canonical_ipv4_syntax(host: &str) -> bool {
    let parts: Vec<&str> = host.split('.').collect();
    if parts.len() != 4 {
        return false;
    }
    parts.iter().all(|p| {
        !p.is_empty()
            && p.len() <= 3
            && p.bytes().all(|b| b.is_ascii_digit())
            && (p.len() == 1 || !p.starts_with('0'))
            && p.parse::<u8>().is_ok()
    })
}

fn looks_like_obfuscated_ipv4(host: &str) -> bool {
    if host.bytes().all(|b| b.is_ascii_digit()) {
        return true;
    }
    if host.starts_with("0x") && host[2..].bytes().all(|b| b.is_ascii_hexdigit()) {
        return true;
    }
    let parts: Vec<&str> = host.split('.').collect();
    if (2..=4).contains(&parts.len())
        && parts.iter().all(|p| {
            !p.is_empty()
                && (p.bytes().all(|b| b.is_ascii_digit())
                    || (p.starts_with("0x") && p.len() > 2 && p[2..].bytes().all(|b| b.is_ascii_hexdigit())))
        })
    {
        return !is_canonical_ipv4_syntax(host);
    }
    false
}

/// Validate URL scheme, host syntax, credentials, and resolved public IPs (with optional custom resolver for tests).
pub fn validate_target_url<F>(raw: &str, resolver: F) -> Result<(Url, IpAddr), NetGuardError>
where
    F: Fn(&str, u16) -> Result<Vec<IpAddr>, NetGuardError>,
{
    let mut raw = raw.trim();
    if raw.len() >= 2
        && ((raw.starts_with('"') && raw.ends_with('"'))
            || (raw.starts_with('\'') && raw.ends_with('\'')))
    {
        raw = raw[1..raw.len() - 1].trim();
    }
    let trimmed = raw.trim_end_matches([',', ';', '!', '?']);
    if trimmed.is_empty()
        || trimmed
            .chars()
            .any(|c| (c as u32) < 32 || matches!(c, '"' | '<' | '>' | '\\'))
    {
        return Err(NetGuardError("Invalid URL syntax.".into()));
    }
    let lower = trimmed.to_ascii_lowercase();
    let repaired = if lower.starts_with("https:/") && !lower.starts_with("https://") {
        format!("https://{}", &trimmed[7..])
    } else if lower.starts_with("http:/") && !lower.starts_with("http://") {
        format!("http://{}", &trimmed[6..])
    } else if lower.starts_with("https:") && !lower.starts_with("https://") {
        format!("https://{}", &trimmed[6..])
    } else if lower.starts_with("http:") && !lower.starts_with("http://") {
        format!("http://{}", &trimmed[5..])
    } else {
        trimmed.to_string()
    };
    let candidate = if repaired.contains("://") {
        repaired
    } else {
        format!("https://{repaired}")
    };
    // Reject whitespace inside authority/host while encoding spaces in path/query.
    let after_scheme = candidate.split_once("://").map(|(_, rest)| rest).unwrap_or("");
    let authority = after_scheme.split(['/', '?', '#']).next().unwrap_or("");
    if authority.chars().any(char::is_whitespace) {
        return Err(NetGuardError("Invalid URL host syntax.".into()));
    }
    let encoded = candidate.replace(' ', "%20");
    let parsed = Url::parse(&encoded).map_err(|_| NetGuardError("Only valid http:// or https:// URLs are permitted.".into()))?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err(NetGuardError("Only http:// or https:// URLs are permitted.".into()));
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err(NetGuardError("URLs with embedded credentials are refused.".into()));
    }
    let raw_host = parsed
        .host_str()
        .ok_or_else(|| NetGuardError("URL is missing a host.".into()))?;
    let host = raw_host
        .trim()
        .trim_matches(['[', ']'])
        .to_lowercase()
        .trim_end_matches('.')
        .to_string();
    if host.is_empty() || host.contains('@') || host.contains('%') {
        return Err(NetGuardError("Invalid or scoped host refused.".into()));
    }
    if BLOCKED_HOSTS.contains(&host.as_str()) || BLOCKED_SUFFIXES.iter().any(|s| host.ends_with(s)) {
        return Err(NetGuardError(format!("Refused private or loopback host: {host}")));
    }
    if let Ok(ip) = host.parse::<IpAddr>() {
        validate_public_ip(ip)?;
        return Ok((parsed, ip));
    }
    if looks_like_obfuscated_ipv4(&host) {
        return Err(NetGuardError(format!("Refused non-canonical numeric host: {host}")));
    }
    let port = parsed.port_or_known_default().unwrap_or(80);
    let ips = resolver(&host, port)?;
    if ips.is_empty() {
        return Err(NetGuardError(format!("Could not resolve public host: {host}")));
    }
    let mut first = None;
    for ip in ips {
        validate_public_ip(ip)?;
        if first.is_none() {
            first = Some(ip);
        }
    }
    Ok((parsed, first.expect("non-empty")))
}

pub fn system_resolve(host: &str, port: u16) -> Result<Vec<IpAddr>, NetGuardError> {
    let addrs = (host, port)
        .to_socket_addrs()
        .map_err(|_| NetGuardError(format!("Could not resolve public host: {host}")))?;
    Ok(addrs.map(|sa| sa.ip()).collect())
}

/// Fetch a public URL validating every redirect hop against `validate_target_url` (no auto-redirects).
pub async fn safe_fetch_text(raw_url: &str, max_bytes: usize) -> Result<(String, u16, String), NetGuardError> {
    let client = Client::builder()
        .redirect(Policy::none())
        .timeout(Duration::from_secs(15))
        .connect_timeout(Duration::from_secs(6))
        .user_agent("Dracula/0.8 (SSRF-guarded fetch)")
        .build()
        .map_err(|e| NetGuardError(format!("HTTP client init failed: {e}")))?;

    let mut current = raw_url.to_string();
    for _hop in 0..=MAX_REDIRECTS {
        let (parsed, _pinned_ip) = validate_target_url(&current, system_resolve)?;
        let resp = client
            .get(parsed.clone())
            .send()
            .await
            .map_err(|e| NetGuardError(format!("Fetch failed: {e}")))?;
        let status = resp.status().as_u16();
        if matches!(status, 301 | 302 | 303 | 307 | 308) {
            let loc = resp
                .headers()
                .get("location")
                .and_then(|v| v.to_str().ok())
                .ok_or_else(|| NetGuardError("Redirect missing Location header.".into()))?;
            let next = parsed
                .join(loc)
                .map_err(|_| NetGuardError("Invalid redirect URL.".into()))?;
            current = next.to_string();
            continue;
        }
        let body = resp.bytes().await.map_err(|e| NetGuardError(format!("Body read failed: {e}")))?;
        let slice = &body[..body.len().min(max_bytes)];
        return Ok((parsed.to_string(), status, String::from_utf8_lossy(slice).into_owned()));
    }
    Err(NetGuardError("Too many redirects.".into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_loopback_metadata_obfuscated_and_nat64_ips() {
        let fake_ok = |_h: &str, _p: u16| Ok(vec![IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34))]);
        let fake_rebind = |_h: &str, _p: u16| Ok(vec![IpAddr::V4(Ipv4Addr::new(127, 0, 0, 1))]);

        assert!(validate_target_url("https://example.org/", fake_ok).is_ok());
        assert!(validate_target_url("example.org/search?q=kimi ai", fake_ok).is_ok());
        assert!(validate_target_url("\"https://www.youtube.com/results?search_query=kimi ai\"", fake_ok).is_ok());
        assert!(validate_target_url("https:/example.org/", fake_ok).is_ok());
        assert!(validate_target_url("http://evil .example.org/", fake_ok).is_err());
        for bad in [
            "http://127.0.0.1/",
            "http://localhost./",
            "http://0x7f000001/",
            "http://2130706433/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.64.0.1/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[64:ff9b::127.0.0.1]/",
            "http://metadata.google.internal/",
            "https://user:pass@example.org/",
            "file:///etc/passwd",
        ] {
            assert!(validate_target_url(bad, fake_ok).is_err(), "expected blocked: {bad}");
        }
        assert!(validate_target_url("https://rebind.example.org/", fake_rebind).is_err());
    }
}
