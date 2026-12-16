import { Check, KeyRound, Mic, Settings2, Square, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, native } from "./api";
import { Modal } from "./Connections";

type VoiceStatus = {
  active: "gemini" | "openai" | "whisper" | "browser";
  backends: { gemini: boolean; openai: boolean; whisper: boolean };
  keychain: string;
  modelsDir: string;
};

type BrowserSpeech = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((e: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

const ENGINE_LABELS: Record<string, string> = {
  gemini: "Gemini Flash",
  openai: "OpenAI",
  whisper: "Local Whisper",
  browser: "Browser mic",
};

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      const res = String(reader.result || "");
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(new Error("Could not read recorded audio."));
    reader.readAsDataURL(blob);
  });
}

function getBrowserSpeech(): (new () => BrowserSpeech) | null {
  const w = window as unknown as Record<string, unknown>;
  return (w.SpeechRecognition || w.webkitSpeechRecognition || null) as
    | (new () => BrowserSpeech)
    | null;
}

function VoiceModal({
  status,
  refresh,
  close,
}: {
  status: VoiceStatus | null;
  refresh: () => Promise<void>;
  close: () => void;
}) {
  const [geminiKey, setGeminiKey] = useState("");
  const [openaiKey, setOpenaiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const save = async (provider: "gemini" | "openai", key: string) => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const res = await api<{ message: string }>("/voice", { provider, key });
      setMsg(res.message);
      if (provider === "gemini") setGeminiKey("");
      else setOpenaiKey("");
      await refresh();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const clear = async (provider: "gemini" | "openai") => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const res = await api<{ message: string }>("/voice", {
        provider,
        clear: true,
      });
      setMsg(res.message);
      await refresh();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="Voice input setup" close={close}>
      <p>
        Speak naturally in Arabic, English, or both mixed together. Audio is
        transcribed into your chat box and works with any Lead (Claude, Codex,
        or agy).
      </p>
      {status && (
        <div className="voiceBadges">
          {(["gemini", "openai", "whisper"] as const).map((k) => (
            <span
              key={k}
              className={"voicePill " + (status.backends[k] ? "on" : "")}
            >
              {status.backends[k] && <Check size={12} />}
              {ENGINE_LABELS[k]}
              {status.active === k ? " · active" : ""}
            </span>
          ))}
        </div>
      )}
      {msg && <p className="green">{msg}</p>}
      {err && <p role="alert">{err}</p>}

      <h3>
        <KeyRound size={15} />
        1. Gemini Flash API (Recommended · Free tier)
      </h3>
      <p>
        Fast (~1s) and accurate for Egyptian Arabic + English coding terms. Get
        a free key from{" "}
        <code dir="ltr" style={{ display: "inline", width: "auto", padding: "2px 6px" }}>
          https://aistudio.google.com/apikey
        </code>{" "}
        and paste it below. Stored encrypted in{" "}
        {status?.keychain || "your OS keychain"} — never in project files.
      </p>
      <div className="voiceRow">
        <input
          type="password"
          dir="ltr"
          placeholder={
            status?.backends.gemini
              ? "Saved (paste new key to replace)"
              : "AIza..."
          }
          value={geminiKey}
          onChange={(e) => setGeminiKey(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              if (!busy && geminiKey.trim()) void save("gemini", geminiKey.trim());
            }
          }}
        />
        <button
          type="button"
          className="primary"
          disabled={busy || !geminiKey.trim()}
          onClick={() => {
            if (geminiKey.trim()) void save("gemini", geminiKey.trim());
          }}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        {status?.backends.gemini && (
          <button
            type="button"
            className="danger"
            disabled={busy}
            aria-label="Remove Gemini key"
            onClick={() => void clear("gemini")}
          >
            <Trash2 size={14} />
          </button>
        )}
      </div>

      <h3>2. OpenAI API key (Optional fallback)</h3>
      <div className="voiceRow">
        <input
          type="password"
          dir="ltr"
          placeholder={
            status?.backends.openai
              ? "Saved (paste new key to replace)"
              : "sk-..."
          }
          value={openaiKey}
          onChange={(e) => setOpenaiKey(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              if (!busy && openaiKey.trim()) void save("openai", openaiKey.trim());
            }
          }}
        />
        <button
          type="button"
          className="secondary"
          disabled={busy || !openaiKey.trim()}
          onClick={() => {
            if (openaiKey.trim()) void save("openai", openaiKey.trim());
          }}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        {status?.backends.openai && (
          <button
            type="button"
            className="danger"
            disabled={busy}
            aria-label="Remove OpenAI key"
            onClick={() => void clear("openai")}
          >
            <Trash2 size={14} />
          </button>
        )}
      </div>

      <h3>3. 100% Offline Local Whisper (Optional)</h3>
      <p>
        No API key needed. Install <code>whisper-cpp</code> and put a GGML model
        in <code dir="ltr">{status?.modelsDir || "~/.mobile-harness/models"}</code>:
      </p>
      <pre dir="ltr">
        brew install whisper-cpp{"\n"}mkdir -p ~/.mobile-harness/models{"\n"}
        curl -L -o ~/.mobile-harness/models/ggml-large-v3-turbo-q5_0.bin
        https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
      </pre>
    </Modal>
  );
}

export function VoiceControls({
  disabled,
  onText,
}: {
  disabled: boolean;
  onText: (spoken: string) => void;
}) {
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [setupOpen, setSetupOpen] = useState(false);
  const [error, setError] = useState("");

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const speechRef = useRef<BrowserSpeech | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api<VoiceStatus>("/voice"));
    } catch {
      // ignore offline
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    if (!recording) {
      setSeconds(0);
      return;
    }
    const id = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

  useEffect(() => {
    return () => {
      streamRef.current?.getTracks().forEach((t) => t.stop());
      speechRef.current?.stop();
    };
  }, []);

  const stopRecording = () => {
    if (speechRef.current) {
      speechRef.current.stop();
      speechRef.current = null;
      setRecording(false);
      return;
    }
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    }
  };

  const startRecording = async () => {
    setError("");
    const hasBackend = Boolean(
      status &&
        (status.backends.gemini ||
          status.backends.openai ||
          status.backends.whisper),
    );

    if (!hasBackend) {
      const SpeechCtor = !native ? getBrowserSpeech() : null;
      if (SpeechCtor) {
        const rec = new SpeechCtor();
        rec.lang = "ar-EG";
        rec.interimResults = false;
        rec.continuous = false;
        rec.onresult = (e) => {
          const spoken = Array.from(e.results)
            .map((r) => r[0]?.transcript || "")
            .join(" ")
            .trim();
          if (spoken) onText(spoken);
        };
        rec.onerror = (e) => {
          setError(`Mic error: ${e.error}`);
          setRecording(false);
        };
        rec.onend = () => {
          speechRef.current = null;
          setRecording(false);
        };
        speechRef.current = rec;
        setRecording(true);
        rec.start();
        return;
      }
      setSetupOpen(true);
      return;
    }

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Microphone recording is unavailable in this environment.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const preferred = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
      const mimeType =
        preferred.find((m) => MediaRecorder.isTypeSupported(m)) || "";
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
      recorderRef.current = recorder;

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        setRecording(false);
        const blob = new Blob(chunksRef.current, {
          type: recorder.mimeType || "audio/webm",
        });
        chunksRef.current = [];
        if (blob.size === 0) return;
        setTranscribing(true);
        try {
          const audio = await blobToBase64(blob);
          const res = await api<{ text: string; engine: string }>(
            "/transcribe",
            {
              audio,
              mime: blob.type || "audio/webm",
            },
          );
          if (res.text.trim()) onText(res.text.trim());
        } catch (e) {
          setError(String(e));
        } finally {
          setTranscribing(false);
        }
      };

      recorder.start();
      setRecording(true);
    } catch (e) {
      setError(
        "Microphone access denied. Allow microphone access in macOS Privacy settings.",
      );
      void e;
    }
  };

  const mm = Math.floor(seconds / 60);
  const ss = String(seconds % 60).padStart(2, "0");
  const engineLabel = status ? ENGINE_LABELS[status.active] : "Voice";

  return (
    <>
      <button
        type="button"
        className={"voiceBtn " + (recording ? "recording" : "")}
        disabled={disabled || transcribing}
        title={
          recording
            ? "Stop recording and transcribe"
            : `Voice input (${engineLabel})`
        }
        aria-label={recording ? "Stop recording" : "Record voice message"}
        onClick={() => (recording ? stopRecording() : void startRecording())}
      >
        {recording ? <Square size={15} /> : <Mic size={16} />}
        {recording && <span>{mm}:{ss}</span>}
        {transcribing && <span>Transcribing…</span>}
      </button>
      <button
        type="button"
        className="voiceConfigBtn"
        title={`Voice settings (${engineLabel})`}
        aria-label="Voice input settings"
        onClick={() => setSetupOpen(true)}
      >
        <Settings2 size={14} />
      </button>
      {error && (
        <small className="danger" role="alert">
          {error}
        </small>
      )}
      {setupOpen &&
        createPortal(
          <VoiceModal
            status={status}
            refresh={loadStatus}
            close={() => setSetupOpen(false)}
          />,
          document.body,
        )}
    </>
  );
}
