/**
 * The admin spectator's chat body (spectator mode, 2026-12-15): the transcript
 * of the room the camera is zoomed into, READ-ONLY — no composer, no action
 * drawer, no invitations. The same transcript markup as `ScenePanel`
 * (`player-scene-body` / `player-scene-row` / `player-scene-scroll` and
 * `SceneView`), so the HUD's picture column, its row measurement and the
 * stylesheet treat it exactly like the playing chat.
 */
import { useCallback, useEffect, useRef, type ReactNode } from 'react';
import { SceneView, useI18n, type SceneLine } from '@anima/player-ui';

export function SpectatorChat({ lines, listening, highlightedId, onRowHover,
  onSpeakLine, speakingLineKey, speakingLineState, aside }: {
  lines: SceneLine[];
  /** false = no location is open: nothing to listen to yet */
  listening: boolean;
  highlightedId?: number | null;
  onRowHover?: (id: number | null) => void;
  onSpeakLine?: (line: SceneLine) => void;
  speakingLineKey?: string | null;
  speakingLineState?: 'loading' | 'playing' | null;
  aside?: ReactNode;
}) {
  const { t } = useI18n();
  // Stick to the bottom like ScenePanel (same 48 px slack, see Hud.tsx).
  const scrollRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  }, []);
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  const transcript = (
    <div className="player-scene-scroll" ref={scrollRef} onScroll={onScroll}>
      <SceneView lines={listening ? lines : []}
        emptyHint={listening ? t('Nothing here yet.') : t('Zoom into a location to listen.')}
        highlightedId={highlightedId} onRowHover={onRowHover}
        onSpeakLine={onSpeakLine} speakingLineKey={speakingLineKey} speakingLineState={speakingLineState} />
    </div>
  );
  return (
    <div className="player-scene-body">
      {aside ? <div className="player-scene-row">{aside}{transcript}</div> : transcript}
    </div>
  );
}
