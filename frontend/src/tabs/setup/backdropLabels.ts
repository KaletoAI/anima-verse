/** One per section, by its place in the list; the number in the segment says the same without colour. */
const COLOURS = ['#58a6ff', '#f0883e', '#3fb950', '#d2a8ff', '#e3b341', '#39c5cf', '#ff7b72', '#f778ba']
export const sectionColour = (index: number): string => COLOURS[index % COLOURS.length]

const NAMES: Record<string, string> = {
  N: 'North', NE: 'North-east', E: 'East', SE: 'South-east', S: 'South', SW: 'South-west', W: 'West', NW: 'North-west',
}
type T = (text: string) => string
export const directionName = (t: T, word: string): string => (NAMES[word] ? t(NAMES[word]) : word)
/** The initials of the translated name: NE is NO in German ("Nord-Ost"). */
export const directionShort = (t: T, word: string): string =>
  directionName(t, word).split('-').map(part => part[0].toUpperCase()).join('')
