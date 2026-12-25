import { elevatorOptions, elevatorSoleOption } from '../game/elevator';
import { gameActions, type HudGameState } from './bus';

/** The bottom row's chip for the ONE offer the F key answers. The scene decides which offer that is (`offer` in
 *  `bus.ts`), so the player always sees what F does; nothing is picked a second time here. */
export function OfferChips({ game, t }: {
  game: Pick<HudGameState, 'offer' | 'elevator' | 'elevatorOpen' | 'stairs'>;
  t: (source: string) => string;
}) {
  const offer = game.offer;
  // Two served storeys leave nothing to choose, so the chip names the one
  // direction F leads and the picker never unfolds (Stairs v2 task 4).
  const soleFloor = game.elevator ? elevatorSoleOption(game.elevator) : null;
  return (
    <>
      {offer?.kind === 'talk' && (
        <div className="hud-talk">
          {t('Press F to talk to {name}').replace('{name}', offer.name)}
        </div>
      )}
      {/* Elevator (E3, floors on foot): the same prompt shape as the talk
          chip. Unfolded (F again, or a click) the prompt becomes one button
          per storey; the current one is not among them. Unlike the prompt
          these are operated, so they take the pointer back (hud.css). With
          only ONE storey to ride to there is nothing to unfold: the chip
          says which way F leads and the press is the ride (Stairs v2
          task 4). */}
      {offer?.kind === 'elevator' && game.elevator && (
        soleFloor !== null ? (
          <div className="hud-talk">
            {soleFloor > game.elevator.current
              ? t('Press F to go up') : t('Press F to go down')}
          </div>
        ) : game.elevatorOpen ? (
          <div className="hud-elevator">
            <span className="hud-elevator-label">{t('Elevator')}</span>
            {elevatorOptions(game.elevator).map((level) => (
              <button key={level} className="hud-elevator-floor"
                onClick={() => gameActions.rideElevator?.(level)}>
                {t('Floor {n}').replace('{n}', String(level))}
              </button>
            ))}
          </div>
        ) : (
          <div className="hud-talk">{t('Press F to use the elevator')}</div>
        )
      )}
      {/* Stairs (stairs task 5): the storey change on foot, and unlike the
          lift there is nothing to choose — a flight leads exactly one storey
          up or down, so the offer IS the button. The scene only
          publishes the offer when the destination storey really has a room
          to enter, so a press can always be honoured. */}
      {offer?.kind === 'stairs' && game.stairs && (
        <div className="hud-elevator">
          <button className="hud-elevator-floor"
            onClick={() => gameActions.rideStairs?.()}>
            {game.stairs.dir === 'up'
              ? t('Take the stairs up') : t('Take the stairs down')}
          </button>
        </div>
      )}
      {/* Entering an adjacent location (stage 3): same prompt shape. The
          scene owns the rule of WHEN the offer stands (opening
          proximity / free rim) and performs the real server entry on F. */}
      {offer?.kind === 'enter' && (
        <div className="hud-talk">
          {t('Press F to enter {name}').replace('{name}', offer.name)}
        </div>
      )}
      {/* An item of the room: F opens its menu (look, take, …). */}
      {offer?.kind === 'item' && (
        <div className="hud-talk">
          {t('Press F to use {name}').replace('{name}', offer.name)}
        </div>
      )}
    </>
  );
}
