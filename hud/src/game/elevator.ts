/** The storey choice as the HUD draws it. Which storeys a lift serves and where
 *  the avatar stands is the scene's (`native/Core/Scene/Doors.cs`). */

/** What the HUD needs to draw the storey choice. */
export interface ElevatorState {
  /** storeys the lift actually serves, ascending (a basement sorts first) */
  levels: number[];
  /** storey the avatar is on — never offered as a destination */
  current: number;
  /** Distance to this storey's holding point (world metres, XZ). The F key
   *  answers the nearest of all standing offers (`offer` in `hud/bus.ts`), and the
   *  reaches differ in size, so the measured metres travel with the offer
   *  instead of being measured a second time by the caller. */
  dist: number;
}

/** Storeys to offer as buttons: everything but the one the avatar is on. */
export function elevatorOptions(state: ElevatorState): number[] {
  return state.levels.filter((lv) => lv !== state.current);
}

/**
 * The ONE storey there is to ride to, or null when there is a choice.
 *
 * A building with two served storeys leaves nothing to pick: the picker would
 * unfold a single button, and the press that opened it could have been the
 * ride. So the offer IS the ride there, exactly as it is on the stairs — from
 * the third storey on the choice comes back.
 */
export function elevatorSoleOption(state: ElevatorState): number | null {
  const options = elevatorOptions(state);
  return options.length === 1 ? options[0] : null;
}

