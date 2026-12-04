/**
 * Turn pasted text (a bulleted / numbered / plain list from an email, Word or PDF)
 * into clean checklist lines.
 *
 * - Strips bullets (•, -, *, –, —), numbering (1. / 1)) and empty checkboxes ([ ]).
 * - Handles several bullets on a single line ("• a • b").
 * - When the text uses bullets, lines without a bullet are treated as the continuation of the
 *   previous item (text wrapped by Word / PDF). Without bullets, every line is its own item.
 * - Drops a trailing "." / ";" / "," and repeated items.
 */

const UNICODE_BULLETS = /[•●▪◦‣⁃]/g;
// ASCII dash / asterisk need a following space ("-5 dB" is not a bullet).
const MARKER = /^(?:[•●▪◦‣⁃]\s*|[-–—*]\s+|\d{1,3}[.)]\s+|\[[ xX]?\]\s*)/;

const MAX_LABEL = 255;

export function parseTaskList(text: string): string[] {
  const prepared = (text || '')
    .replace(/\r/g, '')
    .replace(UNICODE_BULLETS, '\n• ')
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);

  const hasMarkers = prepared.some((l) => MARKER.test(l));
  const items: string[] = [];

  for (const line of prepared) {
    const marked = MARKER.test(line);
    const body = line.replace(MARKER, '').trim();
    if (!body) continue;
    if (!hasMarkers || marked || items.length === 0) {
      items.push(body);
    } else {
      items[items.length - 1] = `${items[items.length - 1]} ${body}`;
    }
  }

  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of items) {
    const label = raw
      .replace(/\s+/g, ' ')
      .replace(/[.;,]+$/, '')
      .trim()
      .slice(0, MAX_LABEL);
    if (!label) continue;
    const key = label.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(label);
  }
  return out;
}
