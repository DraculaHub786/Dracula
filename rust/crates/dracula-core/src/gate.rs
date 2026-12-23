//! Fail-closed Task Contract gate.
//!
//! Direct port of `src/dracula/core/gate.py`.

use std::collections::BTreeSet;

use chrono::{DateTime, Utc};

use crate::contract::{build_contract, TaskContract, RESTRICTED_TOOLS};
use crate::effects::Effect;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Verdict {
    pub allowed: bool,
    pub reason: String,
    pub exceeded_contract: bool,
    pub askable: bool,
    pub always_confirm: bool,
}

impl Verdict {
    pub fn allow() -> Self {
        Self {
            allowed: true,
            reason: String::new(),
            exceeded_contract: false,
            askable: false,
            always_confirm: false,
        }
    }
}

pub fn check(contract: &TaskContract, tool_name: &str, tool_effects: &BTreeSet<Effect>) -> Verdict {
    check_at(contract, tool_name, tool_effects, Utc::now())
}

pub fn check_at(
    contract: &TaskContract,
    tool_name: &str,
    tool_effects: &BTreeSet<Effect>,
    now: DateTime<Utc>,
) -> Verdict {
    if contract.expired(now) {
        return Verdict {
            allowed: false,
            reason: "The task contract expired. Ask the user again.".into(),
            exceeded_contract: true,
            askable: false,
            always_confirm: false,
        };
    }
    if tool_effects.is_empty() {
        return Verdict {
            allowed: false,
            reason: format!(
                "{tool_name} did not declare what it does, so it cannot be checked against the request. Refusing is the only safe answer for a tool with unknown effects."
            ),
            exceeded_contract: true,
            askable: false,
            always_confirm: false,
        };
    }
    let always: Vec<&str> = tool_effects
        .iter()
        .filter(|e| e.is_always_confirm())
        .map(|e| e.as_str())
        .collect();
    if !always.is_empty() {
        return Verdict {
            allowed: false,
            reason: format!(
                "{tool_name} needs {}, which always needs the user's approval - it cannot be granted by the request alone.",
                always.join(", ")
            ),
            exceeded_contract: true,
            askable: true,
            always_confirm: true,
        };
    }
    let missing: Vec<&str> = tool_effects
        .iter()
        .filter(|e| !contract.allowed_effects.contains(e))
        .map(|e| e.as_str())
        .collect();
    if !missing.is_empty() {
        let allowed_list = contract
            .allowed_effects
            .iter()
            .map(|e| e.as_str())
            .collect::<Vec<_>>()
            .join(", ");
        return Verdict {
            allowed: false,
            reason: format!(
                "{tool_name} needs {}, but the request did not ask for that (allowed: {}).",
                missing.join(", "),
                if allowed_list.is_empty() { "nothing yet" } else { &allowed_list }
            ),
            exceeded_contract: true,
            askable: true,
            always_confirm: false,
        };
    }
    if !contract.permits_tool(tool_name, tool_effects, now) {
        return Verdict {
            allowed: false,
            reason: format!("{tool_name} is restricted and needs the user's approval for each use."),
            exceeded_contract: true,
            askable: true,
            always_confirm: true,
        };
    }
    Verdict::allow()
}

#[derive(Debug, Default)]
pub struct ContractGate {
    contract: Option<TaskContract>,
}

impl ContractGate {
    pub fn open_for(&mut self, utterance: &str) -> &TaskContract {
        let needs_new = match &self.contract {
            None => true,
            Some(c) => c.expired(Utc::now()),
        };
        if needs_new {
            self.contract = Some(build_contract(utterance, &[]));
        }
        self.contract.as_ref().expect("just set")
    }

    pub fn is_open(&self) -> bool {
        self.contract.as_ref().is_some_and(|c| !c.expired(Utc::now()))
    }

    pub fn check(&self, tool_name: &str, tool_effects: &BTreeSet<Effect>) -> Verdict {
        match &self.contract {
            None => Verdict {
                allowed: false,
                reason: "No task contract is open for this run.".into(),
                exceeded_contract: true,
                askable: false,
                always_confirm: false,
            },
            Some(c) => check(c, tool_name, tool_effects),
        }
    }

    pub fn grants(&self) -> BTreeSet<String> {
        self.contract
            .as_ref()
            .map(|c| {
                RESTRICTED_TOOLS
                    .iter()
                    .filter(|t| c.allowed_skills.contains(**t))
                    .map(|t| (*t).to_string())
                    .collect()
            })
            .unwrap_or_default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gate_fails_closed_before_open_on_empty_and_on_always_confirm() {
        let mut gate = ContractGate::default();
        assert!(!gate.check("apps_open", &BTreeSet::from([Effect::Navigate])).allowed);

        gate.open_for("open Chrome and send email");
        assert!(!gate.check("unknown_mcp", &BTreeSet::new()).allowed);
        let send_v = gate.check("email_send", &BTreeSet::from([Effect::SendExternal]));
        assert!(!send_v.allowed && send_v.askable && send_v.always_confirm);
        assert!(gate.check("apps_open", &BTreeSet::from([Effect::Navigate])).allowed);

        let restricted_v = gate.check("shell_run", &BTreeSet::from([Effect::Read]));
        assert!(!restricted_v.allowed && restricted_v.always_confirm);
    }
}
