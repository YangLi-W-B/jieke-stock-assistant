import { getStoredAccessToken } from "./client";

export interface WsEnvelope {
  channel: string;
  type: string;
  payload: Record<string, unknown>;
  ts: string;
}

type Listener = (msg: WsEnvelope) => void;

class ReconnectingWsClient {
  private ws: WebSocket | null = null;
  private listeners = new Map<string, Set<Listener>>();
  private activeChannels = new Set<string>();
  private codeRefCounts = new Map<string, number>();
  private reconnectDelay = 1200;
  private pingTimer: number | null = null;
  private reconnectTimer: number | null = null;
  private manualClose = false;

  connect(): void {
    if (typeof window === "undefined" || typeof WebSocket === "undefined") return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    this.manualClose = false;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const tok = getStoredAccessToken();
    const qs = tok ? `?token=${encodeURIComponent(tok)}` : "";
    const url = `${proto}//${window.location.host}/ws${qs}`;

    try {
      this.ws = new WebSocket(url);
    } catch {
      this.scheduleReconnect();
      return;
    }

    this.ws.onopen = () => {
      this.reconnectDelay = 1200;
      // Replay active channel and code subscriptions
      this.activeChannels.forEach((channel) => {
        const codes = channel === "market.quotes" ? Array.from(this.codeRefCounts.keys()) : undefined;
        this.send({ type: "subscribe", channel, codes });
      });
      this.startPing();
    };

    this.ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as WsEnvelope;
        this.listeners.get(msg.channel)?.forEach((fn) => fn(msg));
        this.listeners.get("*")?.forEach((fn) => fn(msg));
      } catch {
        // ignore malformed frames
      }
    };

    this.ws.onclose = (ev) => {
      this.stopPing();
      this.ws = null;
      // Do not loop infinitely on explicit auth rejection (4401)
      if (!this.manualClose && ev.code !== 4401) this.scheduleReconnect();
    };
  }

  disconnect(): void {
    this.manualClose = true;
    this.stopPing();
    if (this.reconnectTimer) window.clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
  }

  subscribe(channel: string, listener: Listener, codes?: string[]): () => void {
    this.connect();
    this.activeChannels.add(channel);
    const uniqueCodes = codes ? Array.from(new Set(codes)) : [];
    const newlyAdded: string[] = [];
    for (const c of uniqueCodes) {
      const prev = this.codeRefCounts.get(c) ?? 0;
      this.codeRefCounts.set(c, prev + 1);
      if (prev === 0) newlyAdded.push(c);
    }

    if (!this.listeners.has(channel)) this.listeners.set(channel, new Set());
    this.listeners.get(channel)!.add(listener);
    this.send({
      type: "subscribe",
      channel,
      codes: uniqueCodes.length > 0 ? uniqueCodes : undefined,
    });

    return () => {
      this.listeners.get(channel)?.delete(listener);
      if (uniqueCodes.length > 0) {
        const toUnsub: string[] = [];
        for (const c of uniqueCodes) {
          const nextCount = (this.codeRefCounts.get(c) ?? 1) - 1;
          if (nextCount <= 0) {
            this.codeRefCounts.delete(c);
            toUnsub.push(c);
          } else {
            this.codeRefCounts.set(c, nextCount);
          }
        }
        if (toUnsub.length > 0) {
          this.send({ type: "unsubscribe", channel, codes: toUnsub });
        }
      }
      if ((this.listeners.get(channel)?.size ?? 0) === 0) {
        this.activeChannels.delete(channel);
        this.send({ type: "unsubscribe", channel });
      }
    };
  }

  cancel(target: string, extra?: Record<string, unknown>): void {
    this.send({ type: "cancel", target, ...(extra ?? {}) });
  }

  private send(data: Record<string, unknown>): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data));
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = window.setInterval(() => this.send({ type: "ping" }), 25000);
  }

  private stopPing(): void {
    if (this.pingTimer) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer) window.clearTimeout(this.reconnectTimer);
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectDelay = Math.min(15000, Math.round(this.reconnectDelay * 1.6));
      this.connect();
    }, this.reconnectDelay);
  }
}

export const wsClient = new ReconnectingWsClient();
