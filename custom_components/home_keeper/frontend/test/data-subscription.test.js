/** The push for a change of the Home Keeper data: `data-subscription.ts`. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DataSubscription, LoadWait, PUSH_WAIT_MS, SUBSCRIBE_RETRY_MS } from '../src/data-subscription.ts';

/** A connection whose answers wait for `open(n)` or `refuse(n)`. */
function connection() {
  const subs = [];
  const ready = new Set();
  return {
    subs,
    ready,
    addEventListener: (type, cb) => type === 'ready' && ready.add(cb),
    removeEventListener: (type, cb) => type === 'ready' && ready.delete(cb),
    reconnect: () => ready.forEach((cb) => cb()),
    subscribeMessage: (cb, msg, options) =>
      new Promise((resolve, reject) => {
        const sub = { cb, msg, options, ended: 0 };
        sub.open = async () => {
          cb({});
          resolve(() => sub.ended++);
          await Promise.resolve();
        };
        sub.refuse = async () => {
          reject(new Error('no'));
          await Promise.resolve();
        };
        subs.push(sub);
      }),
  };
}

const hass = (conn) => ({ connection: conn });

function start() {
  const changed = vi.fn();
  return { changed, push: new DataSubscription(changed), conn: connection() };
}

describe('LoadWait', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('loads 1 time for all the changes during the wait', () => {
    const load = vi.fn();
    const wait = new LoadWait(load);
    wait.start();
    vi.advanceTimersByTime(PUSH_WAIT_MS - 1);
    wait.start();
    expect(load).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(load).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(PUSH_WAIT_MS);
    expect(load).toHaveBeenCalledTimes(1);
    wait.start();
    vi.advanceTimersByTime(PUSH_WAIT_MS);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('does not load after a stop, and a new start waits the full time', () => {
    const load = vi.fn();
    const wait = new LoadWait(load);
    wait.start();
    vi.advanceTimersByTime(PUSH_WAIT_MS - 1);
    wait.stop();
    wait.start();
    vi.advanceTimersByTime(PUSH_WAIT_MS - 1);
    expect(load).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(load).toHaveBeenCalledTimes(1);
    wait.start();
    wait.stop();
    vi.advanceTimersByTime(PUSH_WAIT_MS);
    expect(load).toHaveBeenCalledTimes(1);
  });
});

describe('DataSubscription', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('has 1 subscription, and tells each message after the first one', async () => {
    const { changed, push, conn } = start();
    for (let i = 0; i < 3; i++) void push.update(hass(conn));
    expect(conn.subs.map((s) => s.msg)).toEqual([{ type: 'home_keeper/subscribe' }]);
    await conn.subs[0].open();
    void push.update(hass(conn));
    expect(conn.subs).toHaveLength(1);
    expect(changed).not.toHaveBeenCalled();
    conn.subs[0].cb({});
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it('waits after a refusal, and then hears of what it missed', async () => {
    const { changed, push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].refuse();
    vi.advanceTimersByTime(SUBSCRIBE_RETRY_MS - 1);
    void push.update(hass(conn));
    expect(conn.subs).toHaveLength(1);
    // With no `hass` update.
    vi.advanceTimersByTime(1);
    expect(conn.subs).toHaveLength(2);
    await conn.subs[1].open();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it('asks a new connection at once after a refusal', async () => {
    const { push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].refuse();
    const next = connection();
    void push.update(hass(next));
    expect(next.subs).toHaveLength(1);
    expect(conn.ready.size).toBe(0);
    vi.advanceTimersByTime(SUBSCRIBE_RETRY_MS);
    expect(conn.subs).toHaveLength(1);
  });

  it('1 reconnect during the wait is 1 attempt', async () => {
    const { push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].refuse();
    conn.reconnect();
    vi.advanceTimersByTime(SUBSCRIBE_RETRY_MS);
    expect(conn.subs).toHaveLength(2);
  });

  it('subscribes again after a reconnect, also when Home Keeper is not ready', async () => {
    const { changed, push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].open();
    expect(conn.subs[0].options).toEqual({ resubscribe: false });
    conn.reconnect();
    expect(conn.subs).toHaveLength(2);
    await conn.subs[1].refuse();
    vi.advanceTimersByTime(SUBSCRIBE_RETRY_MS);
    await conn.subs[2].open();
    expect(changed).toHaveBeenCalledTimes(1);
    conn.subs[2].cb({});
    expect(changed).toHaveBeenCalledTimes(2);
    // The old socket took its subscription with it.
    push.stop();
    expect(conn.subs.map((s) => s.ended)).toEqual([0, 0, 1]);
    conn.reconnect();
    expect(conn.subs).toHaveLength(3);
  });

  it('hears of a change that came while it was stopped', async () => {
    const { changed, push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].open();
    push.stop();
    void push.update(hass(conn));
    await conn.subs[1].open();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it('ends the subscription of the connection before', async () => {
    const { changed, push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].open();
    void push.update(hass(connection()));
    expect(conn.subs[0].ended).toBe(1);
    conn.subs[0].cb({});
    expect(changed).not.toHaveBeenCalled();
  });

  it('ends an answer that comes after the stop', async () => {
    const { push, conn } = start();
    void push.update(hass(conn));
    push.stop();
    await conn.subs[0].open();
    expect(conn.subs[0].ended).toBe(1);
    // The element can come back on the same connection.
    void push.update(hass(conn));
    expect(conn.subs).toHaveLength(2);
  });

  it('keeps 1 of 2 attempts on the same connection', async () => {
    const { push, conn } = start();
    void push.update(hass(conn));
    push.stop();
    void push.update(hass(conn));
    for (const sub of conn.subs) await sub.open();
    expect(conn.subs.map((s) => s.ended)).toEqual([1, 0]);
    push.stop();
    expect(conn.subs.map((s) => s.ended)).toEqual([1, 1]);
  });

  it('does not try again after a stop', async () => {
    for (const refuseFirst of [true, false]) {
      const { push, conn } = start();
      void push.update(hass(conn));
      if (refuseFirst) await conn.subs[0].refuse();
      await Promise.resolve();
      push.stop();
      if (!refuseFirst) await conn.subs[0].refuse();
      await vi.advanceTimersByTimeAsync(SUBSCRIBE_RETRY_MS);
      expect(conn.subs).toHaveLength(1);
    }
  });

  it('needs a connection that can subscribe', async () => {
    const { push } = start();
    await push.update(undefined);
    await push.update({ connection: {} });
  });
});
