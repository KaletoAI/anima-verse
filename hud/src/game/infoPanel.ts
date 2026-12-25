/** Plain location information, computed by the scene and rendered by the HUD. */
export interface InfoPanelData {
  id: string; name: string; description: string;
  rooms: Array<{ name: string; who: string[] }>;
  present: Array<{ name: string; activity: string; mood: string; travelTo: string; eta: string }>;
  events: Array<{ danger: boolean; text: string }>;
  travel: { distanceM: number | null } | null;
  view: { openable: boolean; open: boolean } | null;
}
