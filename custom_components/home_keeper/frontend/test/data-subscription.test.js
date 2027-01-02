/** The push for a change of the Home Keeper data: `data-subscription.ts`. */
import { describe, expect, it, vi } from 'vitest';
import { DataSubscription } from '../src/data-subscription.ts';

/** A connection whose answers wait for `open(n)` or `refuse(n)`. */
function connection() {
  const subs = [];
  return {
    subs,
    subscribeMessage: (cb, msg) =>
      new Promise((resolve, reject) => {
        const sub = { cb, msg, ended: 0 };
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

describe('DataSubscription', () => {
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

  it('asks 1 time on a connection that refuses, and again on a new one', async () => {
    const { push, conn } = start();
    void push.update(hass(conn));
    await conn.subs[0].refuse();
    void push.update(hass(conn));
    expect(conn.subs).toHaveLength(1);
    const next = connection();
    void push.update(hass(next));
    expect(next.subs).toHaveLength(1);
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
    expect(conn.subs.map((s) => s.ended).sort()).toEqual([0, 1]);
    push.stop();
    expect(conn.subs.map((s) => s.ended)).toEqual([1, 1]);
  });

  it('needs a connection that can subscribe', async () => {
    const { push } = start();
    await push.update(undefined);
    await push.update({ connection: {} });
  });
});
