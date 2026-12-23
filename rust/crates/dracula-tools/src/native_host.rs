//! Chrome MV3 native messaging framing (`u32` little-endian length prefix + UTF-8 JSON).

use std::io::{self, Read, Write};

use serde_json::Value;

pub const MAX_MESSAGE_BYTES: usize = 1024 * 1024;

pub fn write_frame<W: Write>(mut writer: W, msg: &Value) -> io::Result<()> {
    let bytes = serde_json::to_vec(msg).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
    if bytes.len() > MAX_MESSAGE_BYTES {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "frame exceeds 1 MiB limit"));
    }
    let len = (bytes.len() as u32).to_le_bytes();
    writer.write_all(&len)?;
    writer.write_all(&bytes)?;
    writer.flush()
}

pub fn read_frame<R: Read>(mut reader: R) -> io::Result<Option<Value>> {
    let mut len_buf = [0u8; 4];
    match reader.read_exact(&mut len_buf) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(e) => return Err(e),
    }
    let len = u32::from_le_bytes(len_buf) as usize;
    if len == 0 || len > MAX_MESSAGE_BYTES {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid native messaging frame length"));
    }
    let mut buf = vec![0u8; len];
    reader.read_exact(&mut buf)?;
    let val = serde_json::from_slice(&buf).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
    Ok(Some(val))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn roundtrips_chrome_native_messaging_frame() {
        let mut buf = Vec::new();
        let payload = json!({ "type": "ping", "version": "0.8.0" });
        write_frame(&mut buf, &payload).unwrap();
        let got = read_frame(&buf[..]).unwrap().unwrap();
        assert_eq!(got, payload);
    }
}
