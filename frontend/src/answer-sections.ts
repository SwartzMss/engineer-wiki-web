const FOOTNOTE_HEADING = /^\\s{0,3}#{1,6}\\s*(?:footnotes?|references?|sources?|脚注|参考资料|参考文献|引用来源|来源)\\s*[:：]?\\s*#*\\s*$/i;

export type AnswerSections = {
  answer: string;
  footnotes: string | null;
};

/**
 * Separate model-authored reference sections from the main answer.
 * These sections are preserved but collapsed and labelled as unverified by the UI.
 */
export function splitAnswerSections(markdown: string): AnswerSections {
  const lines = markdown.split(/\\r?\\n/);
  let fence: { marker: string; length: number } | null = null;
  let headingIndex = -1;

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const fenceMatch = line.match(/^\\s{0,3}(`{3,}|~{3,})/);
    if (fenceMatch) {
      const marker = fenceMatch[1][0];
      const length = fenceMatch[1].length;
      if (!fence) fence = { marker, length };
      else if (fence.marker === marker && length >= fence.length) fence = null;
      continue;
    }
    if (!fence && FOOTNOTE_HEADING.test(line)) {
      headingIndex = index;
      break;
    }
  }

  if (headingIndex < 0) return { answer: markdown, footnotes: null };

  const answer = lines.slice(0, headingIndex).join("\\n").trimEnd();
  const footnotes = lines.slice(headingIndex + 1).join("\\n").trim();
  if (!answer.trim() || !footnotes) return { answer: markdown, footnotes: null };

  return { answer, footnotes };
}
