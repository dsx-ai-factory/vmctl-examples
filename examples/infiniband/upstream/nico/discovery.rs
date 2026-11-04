// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: Apache-2.0

// Authored integration caller, not an upstream test. The linked NICo library
// and its public discovery_ibs implementation are built without source edits.
use std::fmt::Write;

fn json(value: &str) -> String {
    let mut result = String::from("\"");
    for ch in value.chars() {
        match ch {
            '"' => result.push_str("\\\""),
            '\\' => result.push_str("\\\\"),
            '\n' => result.push_str("\\n"),
            '\r' => result.push_str("\\r"),
            '\t' => result.push_str("\\t"),
            ch if ch < ' ' => write!(result, "\\u{:04x}", ch as u32).expect("write to String"),
            ch => result.push(ch),
        }
    }
    result.push('"');
    result
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let interfaces = carbide_host_support::hardware_enumeration::discovery_ibs()?;
    let mut records = Vec::new();
    for interface in interfaces {
        let properties = interface.pci_properties.ok_or("NICo discovery omitted PCI properties")?;
        records.push(format!(
            "{{\"guid\":{},\"pci_slot\":{},\"vendor\":{},\"device\":{},\"path\":{},\"numa_node\":{}}}",
            json(&interface.guid), json(properties.slot.as_deref().unwrap_or("")),
            json(&properties.vendor), json(&properties.device), json(&properties.path), properties.numa_node,
        ));
    }
    println!("{{\"schema_version\":1,\"authored_caller\":true,\"upstream_revision\":\"bec20b3d352c7f2afef2a6109f6ac24f5b36aa5a\",\"function\":\"carbide_host_support::hardware_enumeration::discovery_ibs\",\"interfaces\":[{}]}}", records.join(","));
    Ok(())
}
