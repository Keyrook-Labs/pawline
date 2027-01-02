import { EventEmitter } from "node:events";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openConsoleFeed, SimRelay } from "./relay";
import { startTwilioCall } from "./twilio";

const sdk = vi.hoisted(() => ({ connect: vi.fn(), destroy: vi.fn(), on: vi.fn() }));
vi.mock("@twilio/voice-sdk", () => ({
  Device: class {
    connect = sdk.connect;
    destroy = sdk.destroy;
    on = sdk.on;
  },
}));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe("Twilio call lifecycle", () => {
  const call = Object.assign(new EventEmitter(), {
    sendDigits: vi.fn(), disconnect: vi.fn(), status: vi.fn(),
  });
  const end = vi.fn();
  const connection = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => ({ token: "fixture" }) }));
    call.removeAllListeners();
    call.status.mockReturnValue("connecting");
    sdk.connect.mockResolvedValue(call);
  });

  it("waits for acceptance, reports audio recovery and sends only valid DTMF", async () => {
    const handle = await startTwilioCall(new AbortController().signal, end, connection);
    expect(connection).not.toHaveBeenCalled();
    for (const ev of ["accept", "reconnecting", "reconnected"]) call.emit(ev);
    expect(connection.mock.calls).toEqual([[true], [false], [true]]);
    for (const digit of ["2", "w", "*", "12", "#"]) handle.dtmf(digit);
    handle.hangup();
    handle.dtmf("1");
    expect(call.sendDigits.mock.calls).toEqual([["2"], ["*"], ["#"]]);
    expect(end.mock.calls).toEqual([[false]]);
  });

  it.each(["error", "cancel", "reject", "disconnect", "device-error"])("cleans up %s once", async (event) => {
    call.status.mockReturnValue("open");
    const handle = await startTwilioCall(new AbortController().signal, end, connection);
    if (event === "device-error") sdk.on.mock.calls[0][1]();
    else call.emit(event);
    call.emit("disconnect");
    call.emit("reconnected");
    handle.hangup();
    expect(sdk.destroy).toHaveBeenCalledTimes(1);
    expect(end.mock.calls).toEqual([[!["cancel", "disconnect"].includes(event)]]);
    expect(connection.mock.calls).toEqual([[true]]);
  });

  it("destroys the device and hides provider details on connect rejection", async () => {
    sdk.connect.mockRejectedValue(new Error("private diagnostic"));
    await expect(startTwilioCall(new AbortController().signal, end, connection)).rejects.toThrow(/^Voice connection failed$/);
    expect(sdk.destroy).toHaveBeenCalledTimes(1);
    expect(end).not.toHaveBeenCalled();
  });

  it("disposes of a late connection after the user cancels", async () => {
    let resolve!: (result: typeof call) => void;
    const controller = new AbortController();
    sdk.connect.mockReturnValue(new Promise<typeof call>((done) => { resolve = done; }));
    const pending = startTwilioCall(controller.signal, end, connection);
    await vi.waitFor(() => expect(sdk.connect).toHaveBeenCalled());
    controller.abort();
    expect(sdk.destroy).toHaveBeenCalledTimes(1);
    resolve(call);
    await expect(pending).rejects.toThrow(/canceled/);
    expect(call.disconnect).toHaveBeenCalledTimes(1);
    expect(end).not.toHaveBeenCalled();
    expect(connection).not.toHaveBeenCalled();
  });

  it("never dials when a canceled token request resolves", async () => {
    const controller = new AbortController();
    const pending = startTwilioCall(controller.signal, end, connection);
    controller.abort();
    await expect(pending).rejects.toThrow();
    expect(sdk.connect).not.toHaveBeenCalled();
  });

  it("does not expose the server error body", async () => {
    vi.stubGlobal("fetch", async () => ({ ok: false, status: 429, json: async () => ({ detail: "private" }) }));
    await expect(startTwilioCall(new AbortController().signal, end, connection)).rejects.toThrow(/^Voice token unavailable \(429\)$/);
    expect(sdk.connect).not.toHaveBeenCalled();
  });
});

describe("relay and console WebSockets", () => {
  const sockets: FakeSocket[] = [];
  class FakeSocket {
    static OPEN = 1;
    readyState = 1;
    onopen!: () => void;
    onmessage!: (ev: { data: string }) => void;
    onclose!: (ev: { code: number }) => void;
    send = vi.fn();
    close = vi.fn();
    constructor(readonly url: string, readonly protocols?: string[]) { sockets.push(this); }
  }
  const handlers = { onClose: vi.fn(), onEnd: vi.fn(), onText: vi.fn(), onLanguage: vi.fn() };
  const status = vi.fn();
  const snapshot = vi.fn();
  beforeEach(() => {
    sockets.length = 0;
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
  });

  it("rejects a relay handshake that closes without an error", async () => {
    const pending = new SimRelay("ws://test", "SIM-test", handlers).connect();
    sockets[0].onclose({ code: 1006 });
    await expect(pending).rejects.toThrow(/closed/);
    expect(handlers.onClose).toHaveBeenCalledTimes(1);
  });

  it("cancellation prevents late setup, end and text events reaching another call", async () => {
    const relay = new SimRelay("ws://test", "SIM-test", handlers);
    const pending = relay.connect();
    relay.close();
    sockets[0].onopen();
    sockets[0].onmessage({ data: '{"type":"end"}' });
    sockets[0].onmessage({ data: '{"type":"text"}' });
    await expect(pending).rejects.toThrow();
    expect(sockets[0].send).not.toHaveBeenCalled();
    expect(handlers.onEnd).not.toHaveBeenCalled();
    expect(handlers.onText).not.toHaveBeenCalled();
  });

  it("recovers the same authenticated feed, ignores stale frames and cancels backoff", () => {
    const feed = openConsoleFeed("ws://test", "pstn", "fixture", snapshot, status);
    sockets[0].onclose({ code: 1006 });
    vi.advanceTimersByTime(500);
    expect(sockets[1].url).toBe("ws://test/ws/console/pstn");
    expect(sockets[1].protocols).toEqual(["pawline.console", "auth.fixture"]);
    sockets[0].onmessage({ data: '{"type":"waiting"}' });
    sockets[1].onmessage({ data: '{"type":"snapshot","session":{"sessionId":"phone"}}' });
    expect(status.mock.calls).toEqual([["retrying"], ["open"]]);
    expect(snapshot).toHaveBeenCalledTimes(1);
    sockets[1].onclose({ code: 1006 });
    vi.advanceTimersByTime(500);
    sockets[2].onmessage({ data: '{"type":"waiting"}' });
    expect(status).toHaveBeenLastCalledWith("waiting");
    sockets[2].onclose({ code: 1006 });
    feed.close();
    vi.runAllTimers();
    expect(sockets).toHaveLength(3);
  });

  it.each([1006, 1008])("bounds retries and distinguishes policy closes (%i)", (code) => {
    openConsoleFeed("ws://test", "pstn", null, snapshot, status);
    for (let i = 0; i < (code === 1008 ? 1 : 4); i++) {
      sockets[i].onclose({ code });
      vi.runAllTimers();
    }
    expect(status).toHaveBeenLastCalledWith(code === 1008 ? "denied" : "closed");
    expect(sockets).toHaveLength(code === 1008 ? 1 : 4);
  });
});
