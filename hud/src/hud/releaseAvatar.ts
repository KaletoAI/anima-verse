import { releaseCharacter, switchCharacter } from '../api';
import { gameActions } from './bus';

/**
 * Give up control of the avatar and reload into the spectator view: the ONE
 * release path, used by the game menu's "Release avatar" and the top bar's
 * "Spectate" (spectator mode). The page reload rebuilds the world for the
 * released session; on a failure the avatar switch lock is lifted again and
 * the error is thrown to the caller, which shows it.
 */
export async function releaseAvatar(): Promise<void> {
  gameActions.avatarChanging?.(true);
  try {
    await releaseCharacter();
  } catch (e) {
    gameActions.avatarChanging?.(false);
    throw e;
  }
  gameActions.markResume?.();
  location.reload();
}

/**
 * Take over `name` and reload: the ONE takeover path, used by the game
 * menu's character list and the spectator's "Play {name}" in the top bar.
 * The world that stands belongs to the session just left, so it is rebuilt
 * from scratch — with the resume marker, so boot walks past the title gate.
 * On a failure the lock is lifted again and the error is thrown.
 */
export async function takeOverCharacter(name: string): Promise<void> {
  gameActions.avatarChanging?.(true);
  try {
    await switchCharacter(name);
  } catch (e) {
    gameActions.avatarChanging?.(false);
    throw e;
  }
  gameActions.markResume?.();
  location.reload();
}
