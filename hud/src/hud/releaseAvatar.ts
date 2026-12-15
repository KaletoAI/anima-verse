import { releaseCharacter } from '../api';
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
