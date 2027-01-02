/**
 * The push that says "the Home Keeper data changed", for the panel and the card.
 *
 * The store sends it after each save. So it also covers a change that no entity state
 * shows, such as the check of a step (#658) or a rename (F09-3). The message holds no
 * data, and any signed-in user can subscribe.
 */

import type { Hass } from './types';

export class DataSubscription {
  private _unsub?: () => void;
  /** The connection of the last attempt. A refusal keeps it, so the next `hass` update
   *  does not ask again. */
  private _conn?: Hass['connection'];

  constructor(private readonly _onChange: () => void) {}

  /** Keep 1 subscription on the connection of *hass*. Call it on each `hass` update. */
  async update(hass: Hass | undefined): Promise<void> {
    const conn = hass?.connection;
    if (!conn?.subscribeMessage || this._conn === conn) return;
    this.stop();
    this._conn = conn;
    // The first message comes with the subscription, and the caller has loaded the data.
    // Home Assistant subscribes again after a reconnect. Then that message is a change.
    let first = true;
    try {
      const unsub = await conn.subscribeMessage(
        () => {
          if (!first && this._conn === conn) this._onChange();
          first = false;
        },
        { type: 'home_keeper/subscribe' },
      );
      if (this._conn === conn && !this._unsub) this._unsub = unsub;
      else unsub();
    } catch {
      // An older backend does not have the command. The state signal stays.
    }
  }

  /** End the subscription. A later `update` starts a new one. */
  stop(): void {
    this._unsub?.();
    this._unsub = undefined;
    this._conn = undefined;
  }
}
