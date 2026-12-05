const HEADING = /^\s{0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$/;
const FOOTNOTE_TITLE = /^(?:footnotes?|references?|sources?|脚注|参考资料|参考文献|引用来源|来源)\s*[:：]?$/i;

export type AnswerSections = {
  answer: string;
  footnotes: string | null;
};

/**
 * Separate a trailing model-authored reference section from the main answer.
 * A later same-level or higher-level heading means the candidate is not a
 * trailing section; nested headings remain part of the reference section.
 */
export function splitAnswerSections(markdown: string): AnswerSections {
  const lines = markdown.split(/\r?\n/);
  let fence: { marker: string; length: number } | null = null;
  const headings: Array<{ index: number; level: number; isFootnote: boolean }> = [];

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const fenceMatch = line.match(/^\s{0,3}(\x60{3,}|~{3,})/);
    if (fenceMatch) {
      const marker = fenceMatch[1][0];
      const length = fenceMatch[1].length;
      if (!fence) fence = { marker, length };
      else if (fence.marker === marker && length >= fence.length) fence = null;
      continue;
    }

    if (fence) continue;
    const headingMatch = line.match(HEADING);
    if (!headingMatch) continue;
    const title = headingMatch[2].replace(/\s+#+\s*$/, '').trim();
    if (!title) continue;
    headings.push({
      index,
      level: headingMatch[1].length,
      isFootnote: FOOTNOTE_TITLE.test(title),
    });
  }

  for (const candidate of headings) {
    if (!candidate.isFootnote) continue;
    const hasFollowingSection = headings.some(
      heading => heading.index > candidate.index && heading.level <= candidate.level,
    );
    if (hasFollowingSection) continue;

    const answer = lines.slice(0, candidate.index).join('\n').trimEnd();
    const footnotes = lines.slice(candidate.index + 1).join('\n').trim();
    if (answer.trim() && footnotes) return { answer, footnotes };
  }

  return { answer: markdown, footnotes: null };
}
