use std::collections::HashMap;
use std::num::NonZeroU32;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use aes_gcm::aead::{AeadInPlace, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce as AesNonce};
use chacha20poly1305::{XChaCha20Poly1305, XNonce};
use davey::{DaveSession, MediaType as DaveMediaType};
use futures_util::{SinkExt, StreamExt};
use opus2::{Application, Channels, Decoder as OpusDecoder, Encoder as OpusEncoder};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::UdpSocket;
use tokio::process::Command as TokioCommand;
use tokio::sync::{mpsc, Mutex};
use tokio_tungstenite::{connect_async, tungstenite::Message};

const SAMPLE_RATE: u32 = 48_000;
const CHANNELS: usize = 2;
const FRAME_SAMPLES_PER_CH: usize = 960; // 20ms at 48kHz
const PCM_BYTES_PER_FRAME: usize = FRAME_SAMPLES_PER_CH * CHANNELS * 2; // s16le stereo

const MODE_AES256_GCM: &str = "aead_aes256_gcm_rtpsize";
const MODE_XCHACHA20: &str = "aead_xchacha20_poly1305_rtpsize";

#[derive(Debug, Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case")]
enum ControlCommand {
    Connect {
        guild_id: String,
        channel_id: String,
        user_id: String,
        session_id: String,
        endpoint: String,
        token: String,
        #[serde(default)]
        self_mute: bool,
        #[serde(default)]
        self_deaf: bool,
    },
    SetMute {
        self_mute: bool,
        self_deaf: bool,
    },
    Disconnect,
    Quit,
}

#[derive(Debug, Serialize)]
struct StatusEvent {
    event: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    state: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    message: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    mode: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    dave_version: Option<u16>,
}

fn emit(ev: &StatusEvent) {
    if let Ok(line) = serde_json::to_string(ev) {
        println!("{line}");
        let _ = std::io::Write::flush(&mut std::io::stdout());
    }
}

fn emit_state(state: &str, message: Option<String>) {
    emit(&StatusEvent {
        event: "status".to_string(),
        state: Some(state.to_string()),
        message,
        mode: None,
        dave_version: None,
    });
}

/// When each person was last heard, by user id.
type Heard = Arc<std::sync::Mutex<HashMap<u64, Instant>>>;

const SPEAKING_HOLD: Duration = Duration::from_millis(300);
const HEARD_PEAK: u16 = 60; // Discord only sends sound while someone talks, then a few silent frames
const OWN_VOICE_PEAK: u16 = 900; // the microphone always runs, so leave out its noise

fn is_loud(pcm: &[i16], peak: u16) -> bool {
    pcm.iter().any(|s| s.unsigned_abs() > peak)
}

fn note_heard(heard: &Heard, user_id: u64) {
    if let Ok(mut people) = heard.lock() {
        people.insert(user_id, Instant::now());
    }
}

/// Everyone heard a moment ago, in a fixed order.
fn speaking_now(heard: &Heard) -> Vec<String> {
    let Ok(mut people) = heard.lock() else {
        return Vec::new();
    };
    people.retain(|_, at| at.elapsed() < SPEAKING_HOLD);
    let mut ids: Vec<u64> = people.keys().copied().collect();
    ids.sort_unstable();
    ids.iter().map(u64::to_string).collect()
}

/// None means it can't be known, because there is no call here.
fn emit_speaking(user_ids: Option<&[String]>) {
    println!("{}", json!({ "event": "speaking", "user_ids": user_ids }));
}

fn emit_error(msg: impl Into<String>) {
    emit(&StatusEvent {
        event: "error".to_string(),
        state: Some("error".to_string()),
        message: Some(msg.into()),
        mode: None,
        dave_version: None,
    });
}

enum TransportCipher {
    Aes256Gcm(Aes256Gcm),
    XChaCha20(XChaCha20Poly1305),
}

impl TransportCipher {
    fn from_mode(mode: &str, key: &[u8]) -> Result<Self, String> {
        if key.len() != 32 {
            return Err(format!("Expected 32-byte secret_key, got {}", key.len()));
        }
        match mode {
            MODE_AES256_GCM => {
                let cipher = Aes256Gcm::new_from_slice(key)
                    .map_err(|e| format!("AES-256-GCM init failed: {e}"))?;
                Ok(Self::Aes256Gcm(cipher))
            }
            MODE_XCHACHA20 => {
                let cipher = XChaCha20Poly1305::new_from_slice(key)
                    .map_err(|e| format!("XChaCha20 init failed: {e}"))?;
                Ok(Self::XChaCha20(cipher))
            }
            other => Err(format!("Unsupported transport mode: {other}")),
        }
    }

    fn encrypt_rtp(&self, header: &[u8], payload: &[u8], nonce_u32: u32) -> Result<Vec<u8>, String> {
        let mut buf = payload.to_vec();
        let nonce_bytes = nonce_u32.to_be_bytes();

        match self {
            Self::Aes256Gcm(cipher) => {
                let mut nonce = [0u8; 12];
                nonce[..4].copy_from_slice(&nonce_bytes);
                cipher
                    .encrypt_in_place(AesNonce::from_slice(&nonce), header, &mut buf)
                    .map_err(|e| format!("AES encrypt failed: {e}"))?;
            }
            Self::XChaCha20(cipher) => {
                let mut nonce = [0u8; 24];
                nonce[..4].copy_from_slice(&nonce_bytes);
                cipher
                    .encrypt_in_place(XNonce::from_slice(&nonce), header, &mut buf)
                    .map_err(|e| format!("XChaCha encrypt failed: {e}"))?;
            }
        }

        let mut out = Vec::with_capacity(header.len() + buf.len() + 4);
        out.extend_from_slice(header);
        out.extend_from_slice(&buf);
        out.extend_from_slice(&nonce_bytes);
        Ok(out)
    }

    fn decrypt_rtp(&self, pkt: &[u8]) -> Result<Vec<u8>, String> {
        if pkt.len() < 12 + 16 + 4 {
            return Err("RTP packet too short".to_string());
        }
        let has_ext = (pkt[0] & 0x10) != 0;
        let cc = (pkt[0] & 0x0F) as usize;
        let mut header_len = 12 + cc * 4;
        if pkt.len() < header_len + 4 {
            return Err("RTP header truncated".to_string());
        }

        // For rtpsize modes, the unencrypted RTP extension prefix (first 4 bytes) is part of AAD
        let mut ext_words = 0usize;
        if has_ext {
            if pkt.len() < header_len + 4 + 4 {
                return Err("RTP extension truncated".to_string());
            }
            ext_words = u16::from_be_bytes([pkt[header_len + 2], pkt[header_len + 3]]) as usize;
            header_len += 4;
        }

        let nonce_start = pkt.len() - 4;
        let nonce_bytes = &pkt[nonce_start..];
        let header = &pkt[..header_len];
        let mut ciphertext = pkt[header_len..nonce_start].to_vec();

        match self {
            Self::Aes256Gcm(cipher) => {
                let mut nonce = [0u8; 12];
                nonce[..4].copy_from_slice(nonce_bytes);
                cipher
                    .decrypt_in_place(AesNonce::from_slice(&nonce), header, &mut ciphertext)
                    .map_err(|e| format!("AES decrypt failed: {e}"))?;
            }
            Self::XChaCha20(cipher) => {
                let mut nonce = [0u8; 24];
                nonce[..4].copy_from_slice(nonce_bytes);
                cipher
                    .decrypt_in_place(XNonce::from_slice(&nonce), header, &mut ciphertext)
                    .map_err(|e| format!("XChaCha decrypt failed: {e}"))?;
            }
        }

        let ext_bytes = ext_words * 4;
        if ciphertext.len() < ext_bytes {
            return Err("RTP extension body truncated".to_string());
        }
        Ok(ciphertext[ext_bytes..].to_vec())
    }
}

fn build_rtp_header(seq: u16, timestamp: u32, ssrc: u32) -> [u8; 12] {
    let mut h = [0u8; 12];
    h[0] = 0x80; // RTP v2
    h[1] = 0x78; // Payload type 120 (Opus)
    h[2..4].copy_from_slice(&seq.to_be_bytes());
    h[4..8].copy_from_slice(&timestamp.to_be_bytes());
    h[8..12].copy_from_slice(&ssrc.to_be_bytes());
    h
}

fn pick_mode(modes: &[String]) -> Result<String, String> {
    if modes.iter().any(|m| m == MODE_AES256_GCM) {
        return Ok(MODE_AES256_GCM.to_string());
    }
    if modes.iter().any(|m| m == MODE_XCHACHA20) {
        return Ok(MODE_XCHACHA20.to_string());
    }
    Err(format!("No supported AEAD mode in {modes:?}"))
}

async fn udp_ip_discovery(sock: &UdpSocket, ssrc: u32) -> Result<(String, u16), String> {
    let mut pkt = [0u8; 74];
    pkt[0..2].copy_from_slice(&1u16.to_be_bytes()); // Request
    pkt[2..4].copy_from_slice(&70u16.to_be_bytes()); // Length
    pkt[4..8].copy_from_slice(&ssrc.to_be_bytes());
    sock.send(&pkt)
        .await
        .map_err(|e| format!("UDP discovery send failed: {e}"))?;

    let mut resp = [0u8; 74];
    let n = tokio::time::timeout(Duration::from_secs(5), sock.recv(&mut resp))
        .await
        .map_err(|_| "UDP IP discovery timed out".to_string())?
        .map_err(|e| format!("UDP discovery recv failed: {e}"))?;
    if n < 74 {
        return Err(format!("UDP discovery response too short: {n} bytes"));
    }
    let ip_end = resp[8..72].iter().position(|&b| b == 0).unwrap_or(64);
    let ip = std::str::from_utf8(&resp[8..8 + ip_end])
        .map_err(|e| format!("Invalid discovered IP: {e}"))?
        .to_string();
    let port = u16::from_be_bytes([resp[72], resp[73]]);
    Ok((ip, port))
}

fn spawn_pipewire_record() -> Result<tokio::process::Child, String> {
    if let Ok(out) = std::process::Command::new("pactl").args(["get-default-source"]).output() {
        let src = String::from_utf8_lossy(&out.stdout).trim().to_string();
        if !src.is_empty() {
            emit_state("audio", Some(format!("Default mic source: {src}")));
        }
    }
    if let Ok(child) = TokioCommand::new("parec")
        .args([
            "--raw",
            "--rate=48000",
            "--channels=2",
            "--format=s16le",
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
    {
        emit_state("audio", Some("Mic capture started via parec".to_string()));
        return Ok(child);
    }
    let child = TokioCommand::new("pw-record")
        .args([
            "--rate",
            "48000",
            "--channels",
            "2",
            "--format",
            "s16",
            "-",
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Failed to spawn parec or pw-record: {e}"))?;
    emit_state("audio", Some("Mic capture started via pw-record".to_string()));
    Ok(child)
}

fn spawn_pipewire_play() -> Result<tokio::process::Child, String> {
    if let Ok(child) = TokioCommand::new("pacat")
        .args([
            "--playback",
            "--raw",
            "--rate=48000",
            "--channels=2",
            "--format=s16le",
        ])
        .stdin(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
    {
        emit_state("audio", Some("Audio playback started via pacat".to_string()));
        return Ok(child);
    }
    let child = TokioCommand::new("pw-play")
        .args([
            "--rate",
            "48000",
            "--channels",
            "2",
            "--format",
            "s16",
            "-",
        ])
        .stdin(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Failed to spawn pacat or pw-play: {e}"))?;
    emit_state("audio", Some("Audio playback started via pw-play".to_string()));
    Ok(child)
}

fn build_dave_binary_frame(opcode: u8, payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(1 + payload.len());
    out.push(opcode);
    out.extend_from_slice(payload);
    out
}

#[derive(Clone)]
struct VoiceConfig {
    guild_id: String,
    channel_id: String,
    user_id: String,
    session_id: String,
    endpoint: String,
    token: String,
}

async fn run_voice_session(
    cfg: VoiceConfig,
    muted: Arc<AtomicBool>,
    deafened: Arc<AtomicBool>,
    mut stop_rx: tokio::sync::watch::Receiver<bool>,
) {
    let clean_endpoint = cfg
        .endpoint
        .trim_start_matches("wss://")
        .trim_start_matches("https://")
        .trim_end_matches('/');
    let ws_url = format!("wss://{clean_endpoint}/?v=8");
    emit_state("connecting", Some(format!("Connecting to {clean_endpoint}...")));

    let (ws_stream, _) = match connect_async(&ws_url).await {
        Ok(res) => res,
        Err(e) => {
            emit_error(format!("Voice WebSocket connect failed: {e}"));
            return;
        }
    };
    let (mut ws_tx, mut ws_rx) = ws_stream.split();

    let (out_tx, mut out_rx) = mpsc::channel::<Message>(64);
    let writer_task = tokio::spawn(async move {
        while let Some(msg) = out_rx.recv().await {
            if ws_tx.send(msg).await.is_err() {
                break;
            }
        }
    });

    // Identify with DAVE protocol v1 support
    let identify = json!({
        "op": 0,
        "d": {
            "server_id": cfg.guild_id,
            "user_id": cfg.user_id,
            "session_id": cfg.session_id,
            "token": cfg.token,
            "max_dave_protocol_version": 1
        }
    });
    let _ = out_tx.send(Message::Text(identify.to_string())).await;

    let mut ssrc: u32 = 0;
    let seq_ack = Arc::new(AtomicI64::new(-1));
    let mut hb_task: Option<tokio::task::JoinHandle<()>> = None;
    let mut media_tasks: Vec<tokio::task::JoinHandle<()>> = Vec::new();
    let mut udp_sock: Option<Arc<UdpSocket>> = None;
    let ssrc_to_user: Arc<Mutex<HashMap<u32, u64>>> = Arc::new(Mutex::new(HashMap::new()));
    let dave_session: Arc<Mutex<Option<DaveSession>>> = Arc::new(Mutex::new(None));
    let mut dave_version: u16 = 0;
    let heard: Heard = Arc::default();

    let channel_id_u64 = cfg.channel_id.parse::<u64>().unwrap_or(0);
    let user_id_u64 = cfg.user_id.parse::<u64>().unwrap_or(0);

    loop {
        tokio::select! {
            _ = stop_rx.changed() => {
                if *stop_rx.borrow() {
                    break;
                }
            }
            maybe_msg = ws_rx.next() => {
                let Some(Ok(msg)) = maybe_msg else {
                    break;
                };
                match msg {
                    Message::Text(text) => {
                        let Ok(val) = serde_json::from_str::<Value>(&text) else {
                            continue;
                        };
                        if let Some(seq) = val.get("seq").and_then(|s| s.as_i64()) {
                            seq_ack.store(seq, Ordering::Relaxed);
                        }
                        let op = val.get("op").and_then(|v| v.as_u64()).unwrap_or(999);
                        let d = val.get("d").cloned().unwrap_or(Value::Null);

                        match op {
                            8 => {
                                // HELLO
                                let interval_ms = d.get("heartbeat_interval").and_then(|v| v.as_u64()).unwrap_or(13750);
                                if let Some(t) = hb_task.take() {
                                    t.abort();
                                }
                                let tx = out_tx.clone();
                                let seq_ref = seq_ack.clone();
                                hb_task = Some(tokio::spawn(async move {
                                    let mut ticker = tokio::time::interval(Duration::from_millis(interval_ms));
                                    loop {
                                        ticker.tick().await;
                                        let now_ms = SystemTime::now()
                                            .duration_since(UNIX_EPOCH)
                                            .unwrap_or_default()
                                            .as_millis() as u64;
                                        let hb = json!({
                                            "op": 3,
                                            "d": {
                                                "t": now_ms,
                                                "seq_ack": seq_ref.load(Ordering::Relaxed)
                                            }
                                        });
                                        if tx.send(Message::Text(hb.to_string())).await.is_err() {
                                            break;
                                        }
                                    }
                                }));
                            }
                            2 => {
                                // READY
                                ssrc = d.get("ssrc").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                                let ip = d.get("ip").and_then(|v| v.as_str()).unwrap_or("").to_string();
                                let port = d.get("port").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
                                let modes: Vec<String> = d
                                    .get("modes")
                                    .and_then(|v| v.as_array())
                                    .map(|arr| {
                                        arr.iter()
                                            .filter_map(|x| x.as_str().map(|s| s.to_string()))
                                            .collect()
                                    })
                                    .unwrap_or_default();

                                let mode = match pick_mode(&modes) {
                                    Ok(m) => m,
                                    Err(e) => {
                                        emit_error(e);
                                        break;
                                    }
                                };

                                let sock = match UdpSocket::bind("0.0.0.0:0").await {
                                    Ok(s) => s,
                                    Err(e) => {
                                        emit_error(format!("UDP bind failed: {e}"));
                                        break;
                                    }
                                };
                                if let Err(e) = sock.connect(format!("{ip}:{port}")).await {
                                    emit_error(format!("UDP connect failed: {e}"));
                                    break;
                                }
                                let (ext_ip, ext_port) = match udp_ip_discovery(&sock, ssrc).await {
                                    Ok(pair) => pair,
                                    Err(e) => {
                                        emit_error(e);
                                        break;
                                    }
                                };
                                udp_sock = Some(Arc::new(sock));

                                let select = json!({
                                    "op": 1,
                                    "d": {
                                        "protocol": "udp",
                                        "data": {
                                            "address": ext_ip,
                                            "port": ext_port,
                                            "mode": mode
                                        }
                                    }
                                });
                                let _ = out_tx.send(Message::Text(select.to_string())).await;
                            }
                            4 => {
                                // SESSION_DESCRIPTION
                                let mode = d.get("mode").and_then(|v| v.as_str()).unwrap_or(MODE_AES256_GCM).to_string();
                                let secret_key: Vec<u8> = d
                                    .get("secret_key")
                                    .and_then(|v| v.as_array())
                                    .map(|arr| arr.iter().filter_map(|x| x.as_u64().map(|n| n as u8)).collect())
                                    .unwrap_or_default();
                                dave_version = d.get("dave_protocol_version").and_then(|v| v.as_u64()).unwrap_or(0) as u16;

                                if dave_version > 0 {
                                    let _ = NonZeroU32::new(1);
                                    match DaveSession::new(
                                        std::num::NonZeroU16::new(dave_version).unwrap(),
                                        user_id_u64,
                                        channel_id_u64,
                                        None,
                                    ) {
                                        Ok(mut ds) => {
                                            match ds.create_key_package() {
                                                Ok(kp) => {
                                                    let _ = out_tx.send(Message::Binary(build_dave_binary_frame(26, &kp))).await;
                                                    emit_state("dave", Some(format!("DAVE v{dave_version} session initialized (ch={channel_id_u64}), sent key package ({}B)", kp.len())));
                                                }
                                                Err(e) => emit_error(format!("DAVE create_key_package failed: {e:?}")),
                                            }
                                            *dave_session.lock().await = Some(ds);
                                        }
                                        Err(e) => emit_error(format!("DAVE session init failed: {e:?}")),
                                    }
                                }

                                let cipher_tx = match TransportCipher::from_mode(&mode, &secret_key) {
                                    Ok(c) => Arc::new(c),
                                    Err(e) => {
                                        emit_error(e);
                                        break;
                                    }
                                };

                                emit(&StatusEvent {
                                    event: "status".to_string(),
                                    state: Some("connected".to_string()),
                                    message: Some("Standalone voice audio active".to_string()),
                                    mode: Some(mode),
                                    dave_version: Some(dave_version),
                                });

                                if let Some(sock) = udp_sock.clone() {
                                    let tx_pcm_cnt = Arc::new(AtomicU64::new(0));
                                    let tx_udp_cnt = Arc::new(AtomicU64::new(0));
                                    let rx_udp_cnt = Arc::new(AtomicU64::new(0));
                                    let rx_aead_ok = Arc::new(AtomicU64::new(0));
                                    let rx_dave_ok = Arc::new(AtomicU64::new(0));
                                    let rx_dave_err = Arc::new(AtomicU64::new(0));
                                    let rx_opus_ok = Arc::new(AtomicU64::new(0));

                                    {
                                        let st_tx_pcm = tx_pcm_cnt.clone();
                                        let st_tx_udp = tx_udp_cnt.clone();
                                        let st_rx_udp = rx_udp_cnt.clone();
                                        let st_rx_aead = rx_aead_ok.clone();
                                        let st_rx_dok = rx_dave_ok.clone();
                                        let st_rx_derr = rx_dave_err.clone();
                                        let st_rx_opus = rx_opus_ok.clone();
                                        let st_dave = dave_session.clone();
                                        media_tasks.push(tokio::spawn(async move {
                                            let mut ticker = tokio::time::interval(Duration::from_secs(5));
                                            loop {
                                                ticker.tick().await;
                                                let dready = st_dave.lock().await.as_ref().map(|d| d.is_ready()).unwrap_or(false);
                                                emit_state(
                                                    "stats",
                                                    Some(format!(
                                                        "tx_pcm={} tx_udp={} rx_udp={} rx_aead={} rx_dave_ok={} rx_dave_err={} rx_opus={} dave_ready={}",
                                                        st_tx_pcm.load(Ordering::Relaxed),
                                                        st_tx_udp.load(Ordering::Relaxed),
                                                        st_rx_udp.load(Ordering::Relaxed),
                                                        st_rx_aead.load(Ordering::Relaxed),
                                                        st_rx_dok.load(Ordering::Relaxed),
                                                        st_rx_derr.load(Ordering::Relaxed),
                                                        st_rx_opus.load(Ordering::Relaxed),
                                                        dready
                                                    )),
                                                );
                                            }
                                        }));
                                    }

                                    // Tell the plugin who is talking, whenever that changes
                                    let said = heard.clone();
                                    media_tasks.push(tokio::spawn(async move {
                                        let mut ticker = tokio::time::interval(Duration::from_millis(100));
                                        let mut before: Option<Vec<String>> = None;
                                        loop {
                                            ticker.tick().await;
                                            let now = speaking_now(&said);
                                            if before.as_ref() != Some(&now) {
                                                emit_speaking(Some(&now));
                                                before = Some(now);
                                            }
                                        }
                                    }));

                                    // Mark speaking
                                    let speaking = json!({
                                        "op": 5,
                                        "d": {
                                            "speaking": 1,
                                            "delay": 0,
                                            "ssrc": ssrc
                                        }
                                    });
                                    let _ = out_tx.send(Message::Text(speaking.to_string())).await;

                                    // RX task: UDP -> AEAD decrypt -> DAVE decrypt -> Opus decode -> PipeWire play
                                    let rx_sock = sock.clone();
                                    let rx_cipher = cipher_tx.clone();
                                    let rx_deaf = deafened.clone();
                                    let rx_dave = dave_session.clone();
                                    let rx_map = ssrc_to_user.clone();
                                    let rx_heard = heard.clone();
                                    let c_rx_udp = rx_udp_cnt.clone();
                                    let c_rx_aead = rx_aead_ok.clone();
                                    let c_rx_dok = rx_dave_ok.clone();
                                    let c_rx_derr = rx_dave_err.clone();
                                    let c_rx_opus = rx_opus_ok.clone();
                                    media_tasks.push(tokio::spawn(async move {
                                        let mut play_child = match spawn_pipewire_play() {
                                            Ok(c) => c,
                                            Err(e) => {
                                                emit_error(e);
                                                return;
                                            }
                                        };
                                        let mut play_stdin = play_child.stdin.take();
                                        let mut decoders: HashMap<u32, OpusDecoder> = HashMap::new();
                                        let mut udp_buf = vec![0u8; 2048];
                                        let mut pcm_out = vec![0i16; FRAME_SAMPLES_PER_CH * CHANNELS];

                                        while let Ok(n) = rx_sock.recv(&mut udp_buf).await {
                                            if rx_deaf.load(Ordering::Relaxed) || n < 12 {
                                                continue;
                                            }
                                            c_rx_udp.fetch_add(1, Ordering::Relaxed);
                                            let pkt = &udp_buf[..n];
                                            let pkt_ssrc = u32::from_be_bytes([pkt[8], pkt[9], pkt[10], pkt[11]]);
                                            let Ok(mut opus_pkt) = rx_cipher.decrypt_rtp(pkt) else {
                                                continue;
                                            };
                                            c_rx_aead.fetch_add(1, Ordering::Relaxed);

                                            // Decrypt DAVE E2EE frame if active for this sender
                                            let sender = rx_map.lock().await.get(&pkt_ssrc).copied();
                                            if let Some(uid) = sender {
                                                let mut dave_guard = rx_dave.lock().await;
                                                if let Some(ds) = dave_guard.as_mut() {
                                                    if ds.can_passthrough(uid) {
                                                        c_rx_dok.fetch_add(1, Ordering::Relaxed);
                                                    } else {
                                                        match ds.decrypt(uid, DaveMediaType::AUDIO, &opus_pkt) {
                                                            Ok(dec) => {
                                                                c_rx_dok.fetch_add(1, Ordering::Relaxed);
                                                                opus_pkt = dec;
                                                            }
                                                            Err(e) => {
                                                                let nerr = c_rx_derr.fetch_add(1, Ordering::Relaxed);
                                                                if nerr < 3 {
                                                                    emit_error(format!("DAVE decrypt err (uid={uid}, len={}): {e:?}", opus_pkt.len()));
                                                                }
                                                                continue;
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            let decoder = decoders.entry(pkt_ssrc).or_insert_with(|| {
                                                OpusDecoder::new(SAMPLE_RATE, Channels::Stereo).unwrap()
                                            });
                                            if let Ok(samples) = decoder.decode(&opus_pkt, &mut pcm_out, false) {
                                                c_rx_opus.fetch_add(1, Ordering::Relaxed);
                                                if let Some(uid) = sender.filter(|_| is_loud(&pcm_out[..samples * CHANNELS], HEARD_PEAK)) {
                                                    note_heard(&rx_heard, uid);
                                                }
                                                if let Some(stdin) = play_stdin.as_mut() {
                                                    let bytes: Vec<u8> = pcm_out[..samples * CHANNELS]
                                                        .iter()
                                                        .flat_map(|s| s.to_le_bytes())
                                                        .collect();
                                                    let _ = stdin.write_all(&bytes).await;
                                                }
                                            }
                                        }
                                        let _ = play_child.kill().await;
                                    }));

                                    // TX task: PipeWire record -> Opus encode -> DAVE encrypt -> AEAD encrypt -> UDP
                                    let tx_sock = sock.clone();
                                    let tx_cipher = cipher_tx.clone();
                                    let tx_mute = muted.clone();
                                    let tx_deaf = deafened.clone();
                                    let tx_dave = dave_session.clone();
                                    let tx_heard = heard.clone();
                                    let c_tx_pcm = tx_pcm_cnt.clone();
                                    let c_tx_udp = tx_udp_cnt.clone();
                                    media_tasks.push(tokio::spawn(async move {
                                        let mut rec_child = match spawn_pipewire_record() {
                                            Ok(c) => c,
                                            Err(e) => {
                                                emit_error(e);
                                                return;
                                            }
                                        };
                                        let Some(mut rec_stdout) = rec_child.stdout.take() else {
                                            let _ = rec_child.kill().await;
                                            return;
                                        };
                                        let Ok(mut encoder) = OpusEncoder::new(SAMPLE_RATE, Channels::Stereo, Application::Voip) else {
                                            emit_error("Failed to initialize Opus encoder");
                                            let _ = rec_child.kill().await;
                                            return;
                                        };
                                        let mut pcm_bytes = vec![0u8; PCM_BYTES_PER_FRAME];
                                        let mut pcm_i16 = vec![0i16; FRAME_SAMPLES_PER_CH * CHANNELS];
                                        let mut opus_out = vec![0u8; 4000];
                                        let mut rtp_seq: u16 = 0;
                                        let mut rtp_ts: u32 = 0;
                                        let mut nonce_counter: u32 = 0;

                                        while rec_stdout.read_exact(&mut pcm_bytes).await.is_ok() {
                                            c_tx_pcm.fetch_add(1, Ordering::Relaxed);
                                            if tx_mute.load(Ordering::Relaxed) || tx_deaf.load(Ordering::Relaxed) {
                                                rtp_ts = rtp_ts.wrapping_add(FRAME_SAMPLES_PER_CH as u32);
                                                continue;
                                            }
                                            for (i, chunk) in pcm_bytes.chunks_exact(2).enumerate() {
                                                pcm_i16[i] = i16::from_le_bytes([chunk[0], chunk[1]]);
                                            }
                                            if is_loud(&pcm_i16, OWN_VOICE_PEAK) {
                                                note_heard(&tx_heard, user_id_u64);
                                            }
                                            let Ok(encoded_len) = encoder.encode(&pcm_i16, &mut opus_out) else {
                                                continue;
                                            };
                                            let mut frame = opus_out[..encoded_len].to_vec();

                                            {
                                                let mut dave_guard = tx_dave.lock().await;
                                                if let Some(ds) = dave_guard.as_mut() {
                                                    if ds.is_ready() {
                                                        if let Ok(enc) = ds.encrypt_opus(&frame) {
                                                            frame = enc.to_vec();
                                                        }
                                                    }
                                                }
                                            }

                                            let header = build_rtp_header(rtp_seq, rtp_ts, ssrc);
                                            if let Ok(pkt) = tx_cipher.encrypt_rtp(&header, &frame, nonce_counter) {
                                                if tx_sock.send(&pkt).await.is_ok() {
                                                    c_tx_udp.fetch_add(1, Ordering::Relaxed);
                                                }
                                            }
                                            rtp_seq = rtp_seq.wrapping_add(1);
                                            rtp_ts = rtp_ts.wrapping_add(FRAME_SAMPLES_PER_CH as u32);
                                            nonce_counter = nonce_counter.wrapping_add(1);
                                        }
                                        if let Some(mut se) = rec_child.stderr.take() {
                                            let mut err_buf = String::new();
                                            let _ = se.read_to_string(&mut err_buf).await;
                                            let trimmed = err_buf.trim();
                                            if !trimmed.is_empty() {
                                                emit_error(format!("Mic capture stderr: {trimmed}"));
                                            }
                                        }
                                        let _ = rec_child.kill().await;
                                    }));
                                }
                            }
                            5 => {
                                // SPEAKING: map ssrc -> user_id for DAVE decryption
                                if let (Some(u_ssrc), Some(uid_str)) = (
                                    d.get("ssrc").and_then(|v| v.as_u64()),
                                    d.get("user_id").and_then(|v| v.as_str()),
                                ) {
                                    if let Ok(uid) = uid_str.parse::<u64>() {
                                        ssrc_to_user.lock().await.insert(u_ssrc as u32, uid);
                                    }
                                }
                            }
                            21 => {
                                // DAVE_PREPARE_TRANSITION
                                let tx_id = d.get("transition_id").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
                                let proto = d.get("protocol_version").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
                                dave_version = proto;
                                if let Some(ds) = dave_session.lock().await.as_mut() {
                                    let _ = ds.prepare_transition(tx_id, proto);
                                    emit_state("dave", Some(format!("op=21 prepare_transition (tx={tx_id}, proto={proto}, ready={})", ds.is_ready())));
                                }
                                let ready = json!({
                                    "op": 23,
                                    "d": { "transition_id": tx_id }
                                });
                                let _ = out_tx.send(Message::Text(ready.to_string())).await;
                            }
                            22 => {
                                // DAVE_EXECUTE_TRANSITION
                                let tx_id = d.get("transition_id").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
                                if let Some(ds) = dave_session.lock().await.as_mut() {
                                    let _ = ds.execute_transition(tx_id);
                                    emit_state("dave", Some(format!("op=22 execute_transition (tx={tx_id}, ready={})", ds.is_ready())));
                                }
                            }
                            _ => {}
                        }
                    }
                    Message::Binary(bin) => {
                        if bin.len() < 3 {
                            continue;
                        }
                        // Voice Gateway v8 binary frames: 2-byte big-endian seq + 1-byte op + payload
                        let bseq = u16::from_be_bytes([bin[0], bin[1]]) as i64;
                        seq_ack.store(bseq, Ordering::Relaxed);
                        let op = bin[2];
                        let payload = &bin[3..];
                        let mut guard = dave_session.lock().await;
                        let Some(ds) = guard.as_mut() else {
                            emit_state("dave", Some(format!("Binary op={op} ignored (no DaveSession)")));
                            continue;
                        };
                        match op {
                            25 => {
                                // MLS_EXTERNAL_SENDER_PACKAGE
                                match ds.set_external_sender(payload) {
                                    Ok(_) => emit_state("dave", Some("op=25 external sender set".to_string())),
                                    Err(e) => emit_error(format!("op=25 set_external_sender failed: {e:?}")),
                                }
                            }
                            27 => {
                                // MLS_PROPOSALS: first byte is operation_type (0=APPEND, 1=REVOKE)
                                if payload.is_empty() {
                                    continue;
                                }
                                let op_type = if payload[0] == 1 {
                                    davey::ProposalsOperationType::REVOKE
                                } else {
                                    davey::ProposalsOperationType::APPEND
                                };
                                match ds.process_proposals(op_type, &payload[1..], None) {
                                    Ok(Some(commit_welcome)) => {
                                        let mut out = commit_welcome.commit;
                                        if let Some(w) = commit_welcome.welcome {
                                            out.extend_from_slice(&w);
                                        }
                                        let _ = out_tx.send(Message::Binary(build_dave_binary_frame(28, &out))).await;
                                        emit_state("dave", Some(format!("op=27 processed proposals (type={}), sent op=28 ({}B)", payload[0], out.len())));
                                    }
                                    Ok(None) => emit_state("dave", Some(format!("op=27 proposals queued (type={})", payload[0]))),
                                    Err(e) => emit_error(format!("op=27 process_proposals failed (type={}): {e:?}", payload[0])),
                                }
                            }
                            29 => {
                                // MLS_ANNOUNCE_COMMIT_TRANSITION
                                if payload.len() >= 2 {
                                    let tx_id = u16::from_be_bytes([payload[0], payload[1]]);
                                    match ds.process_commit(&payload[2..]) {
                                        Ok(should_prepare) => {
                                            if should_prepare || tx_id == 0 {
                                                let _ = ds.prepare_transition(tx_id, dave_version);
                                            }
                                            emit_state("dave", Some(format!("op=29 commit processed (tx={tx_id}, prep={should_prepare}, ready={})", ds.is_ready())));
                                        }
                                        Err(e) => emit_error(format!("op=29 process_commit failed: {e:?}")),
                                    }
                                    if tx_id != 0 {
                                        let ack = json!({ "op": 23, "d": { "transition_id": tx_id } });
                                        let _ = out_tx.send(Message::Text(ack.to_string())).await;
                                    }
                                }
                            }
                            30 => {
                                // MLS_WELCOME
                                if payload.len() >= 2 {
                                    let tx_id = u16::from_be_bytes([payload[0], payload[1]]);
                                    match ds.process_welcome(&payload[2..], None) {
                                        Ok(_) => {
                                            let _ = ds.prepare_transition(tx_id, dave_version);
                                            emit_state("dave", Some(format!("op=30 welcome processed (tx={tx_id}, ready={})", ds.is_ready())));
                                        }
                                        Err(e) => emit_error(format!("op=30 process_welcome failed: {e:?}")),
                                    }
                                    if tx_id != 0 {
                                        let ack = json!({ "op": 23, "d": { "transition_id": tx_id } });
                                        let _ = out_tx.send(Message::Text(ack.to_string())).await;
                                    }
                                }
                            }
                            other => {
                                emit_state("dave", Some(format!("Binary op={other} ({}B)", payload.len())));
                            }
                        }
                    }
                    Message::Close(_) => break,
                    _ => {}
                }
            }
        }
    }

    if let Some(t) = hb_task {
        t.abort();
    }
    for t in media_tasks {
        t.abort();
    }
    writer_task.abort();
    emit_speaking(None);
    emit_state("disconnected", None);
}

#[tokio::main]
async fn main() {
    let _ = rustls::crypto::ring::default_provider().install_default();
    emit_state("ready", Some("deckycord-voice sidecar initialized".to_string()));

    let stdin = tokio::io::stdin();
    let mut lines = BufReader::new(stdin).lines();

    let muted = Arc::new(AtomicBool::new(false));
    let deafened = Arc::new(AtomicBool::new(false));
    let mut stop_tx: Option<tokio::sync::watch::Sender<bool>> = None;
    let mut session_task: Option<tokio::task::JoinHandle<()>> = None;

    while let Ok(Some(line)) = lines.next_line().await {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let Ok(cmd) = serde_json::from_str::<ControlCommand>(trimmed) else {
            emit_error(format!("Invalid control command: {trimmed}"));
            continue;
        };

        match cmd {
            ControlCommand::Connect {
                guild_id,
                channel_id,
                user_id,
                session_id,
                endpoint,
                token,
                self_mute,
                self_deaf,
            } => {
                if let Some(tx) = stop_tx.take() {
                    let _ = tx.send(true);
                }
                if let Some(t) = session_task.take() {
                    let _ = t.await;
                }
                muted.store(self_mute, Ordering::Relaxed);
                deafened.store(self_deaf, Ordering::Relaxed);

                let (tx, rx) = tokio::sync::watch::channel(false);
                stop_tx = Some(tx);
                let cfg = VoiceConfig {
                    guild_id,
                    channel_id,
                    user_id,
                    session_id,
                    endpoint,
                    token,
                };
                session_task = Some(tokio::spawn(run_voice_session(
                    cfg,
                    muted.clone(),
                    deafened.clone(),
                    rx,
                )));
            }
            ControlCommand::SetMute { self_mute, self_deaf } => {
                muted.store(self_mute, Ordering::Relaxed);
                deafened.store(self_deaf, Ordering::Relaxed);
            }
            ControlCommand::Disconnect => {
                if let Some(tx) = stop_tx.take() {
                    let _ = tx.send(true);
                }
                if let Some(t) = session_task.take() {
                    let _ = t.await;
                }
                emit_state("disconnected", None);
            }
            ControlCommand::Quit => {
                if let Some(tx) = stop_tx.take() {
                    let _ = tx.send(true);
                }
                if let Some(t) = session_task.take() {
                    let _ = t.await;
                }
                break;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn people_count_as_talking_for_a_moment() {
        assert!(is_loud(&[0, -1000], 900));
        assert!(!is_loud(&[0, 5, -60], HEARD_PEAK));
        let heard: Heard = Arc::default();
        note_heard(&heard, 20);
        note_heard(&heard, 3);
        assert_eq!(speaking_now(&heard), ["3", "20"]);
        heard.lock().unwrap().insert(3, Instant::now() - SPEAKING_HOLD * 2);
        assert_eq!(speaking_now(&heard), ["20"]);
    }
}
