/** The stair offer as the scene publishes it. Routing, reach and the climb are
 *  the scene's (`native/Core/Scene/Stairs.cs`). */

/** One landing of a flight in WORLD metres: the storey it serves plus the
 *  point a figure stands on there — the pad's top face (= that storey's floor)
 *  plus the walk clearance, exactly like an elevator stop. */
export interface StairEndPoint {
  level: number;
  x: number;
  y: number;
  z: number;
}

/** What the HUD needs to draw the stair offer: which way the flight leads from
 *  where the avatar stands, and the landing the ride ends on. */
export interface StairPrompt {
  dir: 'up' | 'down';
  dest: StairEndPoint;
  /** Distance to the landing STOOD AT (world metres, XZ) — not to `dest`. The
   *  F key answers the nearest of all standing offers (`offer` in `hud/bus.ts`), and
   *  the reaches differ in size, so the measured metres travel with the
   *  offer instead of being measured a second time by the caller. */
  dist: number;
}
