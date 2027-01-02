/**
 * The push that says "the Home Keeper data changed", for the panel and the card.
 *
 * The store sends it after each save. So it also covers a change that no entity state
 * shows, such as the check of a step (#658) or a rename (F09-3). The message holds no
 * data, and any signed-in user can subscribe.
 */

import type { Hass } from './types';

type Connection = NonNullable<Hass['connection']>;

/** After a refusal, the next attempt on the same connection waits this long. Home
 *  Assistant refuses the command until Home Keeper is set up after a restart. */
export const SUBSCRIBE_RETRY_MS = 10_000;

/** How long a change waits before it starts a load. The push and the entity state of a
 *  page's own save can come before the answer of its command, and the page then loads the
 *  data itself. So 1 load covers all. */
export const PUSH_WAIT_MS = 300;

/** The 1 wait of a page before a live load. The page ends it when a load starts and when it
 *  leaves the DOM. */
export class LoadWait {
  private _timer?: number;

  constructor(private readonly _load: () => void) {}

  /** Start the wait, if none runs. */
  start(): void {
    this._timer ??= window.setTimeout(() => {
      this._timer = undefined;
      this._load();
    }, PUSH_WAIT_MS);
  }

  stop(): void {
    window.clearTimeout(this._timer);
    this._timer = undefined;
  }
}

export class DataSubscription {
  private _conn?: Connection;
  private _unsub?: () => void;
  /** The attempt that counts: it waits for its answer or for its retry, or it is open. */
  private _run?: object;
  /** True when a change can have come with no subscription, so the first message of the
   *  next one counts as a change. */
  private _missed = false;
  /** The timer of the next attempt. The states can stay the same for minutes, so a `hass`
   *  update is not enough. */
  private _retry?: number;

  constructor(private readonly _onChange: () => void) {}

  /** Keep 1 subscription on the connection of *hass*. Call it on each `hass` update, but
   *  not while the element is off the page. */
  async update(hass: Hass | undefined): Promise<void> {
    const conn = hass?.connection;
    if (!conn?.subscribeMessage) return;
    if (this._conn !== conn) {
      this.stop();
      this._conn = conn;
      conn.addEventListener?.('ready', this._reconnected);
    }
    if (!this._run) await this._subscribe(conn);
  }

  /** The data on screen is from before the subscription, so the first message counts as a
   *  change. */
  miss(): void {
    this._missed = true;
  }

  /** End the subscription. A later `update` starts a new one. */
  stop(): void {
    if (!this._conn) return;
    this._conn.removeEventListener?.('ready', this._reconnected);
    this._unsub?.();
    this._unsub = undefined;
    this._conn = undefined;
    this._run = undefined;
    window.clearTimeout(this._retry);
    this._missed = true;
  }

  /** The connection is back, and the subscription ended with the old socket. */
  private _reconnected = (): void => {
    this._unsub = undefined;
    this._missed = true;
    if (this._conn) void this._subscribe(this._conn);
  };

  private async _subscribe(conn: Connection): Promise<void> {
    const run = {};
    this._run = run;
    window.clearTimeout(this._retry);
    // The first message comes with the subscription. The caller loads its data itself the
    // first time.
    let skip = !this._missed;
    try {
      const unsub = await conn.subscribeMessage!(
        () => {
          if (this._run !== run) return;
          this._missed = false;
          if (!skip) this._onChange();
          skip = false;
        },
        { type: 'home_keeper/subscribe' },
        // The library drops a subscription that is refused after a reconnect, so this
        // class subscribes again itself.
        { resubscribe: false },
      );
      if (this._run === run) this._unsub = unsub;
      else unsub();
    } catch {
      // The state signal stays until the next attempt.
      if (this._run !== run) return;
      this._missed = true;
      this._retry = window.setTimeout(() => void this._subscribe(conn), SUBSCRIBE_RETRY_MS);
    }
  }
}
