import type { Element, ElementContent, Root, Text } from "hast";
import type { AnswerTable } from "./answer-evidence";
import type { AnswerFigure } from "./chat-popups";

const orderedStart = /^( {0,3})([0-9۰-۹٠-٩]{1,3})[.)][ \t]+(?=\S)/;
const westernDigits = (value: string) =>
  value.replace(/[۰-۹٠-٩]/g, (digit) => {
    const code = digit.charCodeAt(0);
    return String(code >= 0x6f0 ? code - 0x6f0 : code - 0x660);
  });
const westernNumber = (value: string) => Number(westernDigits(value));

export function linkPassageCitations(text: string, sources: { number: number }[]) {
  const numbers = new Set(sources.map((source) => source.number));
  return text.replace(
    /\[\s*([0-9۰-۹٠-٩]+(?:\s*[,،]\s*[0-9۰-۹٠-٩]+)*)\s*\](?!\()/g,
    (original, group: string) => {
      const ids = group.split(/[,،]/).map(westernNumber);
      if (!ids.every((id) => numbers.has(id))) return original;
      return ids.map((id) => `[${id}](#source-${id})`).join(" ");
    },
  );
}

const digit = "[0-9۰-۹٠-٩]";
const number = String.raw`[+−-]?${digit}+(?:[.,٫٬]${digit}+)*(?:[eE][+-]?${digit}+)?`;
const unit = String.raw`(?:[kcdmµμu]?m(?:[²³]|\^?[23])?|mL|[Ll]|kg|g|t|ft|kPa|MPa|Pa|mbar|bar|psi|rpm|k?Hz|[kM]?W(?:h)?|°[CF]|K|min|[hs]|%)`;
const measurement = new RegExp(
  String.raw`(?<![\p{L}\p{N}_.,٫٬/−-])${number}[\t \u00A0\u2009\u202F]*${unit}(?:[/·]${unit})*(?![\p{L}\p{N}_/^])`,
  "gu",
);
const inlineFormatting = new Set(["strong", "em", "del"]);
const isolatedElements = new Set(["a", "bdi", "code", "pre"]);

type InlineText =
  | { node: Text; text: string }
  | { node: Element; text: string; children: InlineText[] };

function readInlineText(node: ElementContent): InlineText | null {
  if (node.type === "text") return { node, text: node.value };
  if (node.type !== "element" || !inlineFormatting.has(node.tagName)) return null;
  const children = node.children.map(readInlineText);
  if (!children.every((child) => child !== null)) return null;
  return { node, children, text: children.map((child) => child.text).join("") };
}

function sliceInlineText(parts: InlineText[], from: number, to: number): ElementContent[] {
  let offset = 0;
  return parts.flatMap((part): ElementContent[] => {
    const start = Math.max(0, from - offset);
    const end = Math.min(part.text.length, to - offset);
    offset += part.text.length;
    if (start >= end) return [];
    if (start === 0 && end === part.text.length) return [part.node];
    if ("children" in part) {
      return [{ ...part.node, children: sliceInlineText(part.children, start, end) }];
    }
    return [{ ...part.node, value: part.text.slice(start, end) }];
  });
}

function isolateMeasurements(parts: InlineText[]): ElementContent[] {
  const text = parts.map((part) => part.text).join("");
  const matches = [...text.matchAll(measurement)];
  if (!matches.length) return parts.map((part) => part.node);
  const children: ElementContent[] = [];
  let offset = 0;
  for (const match of matches) {
    const end = match.index + match[0].length;
    children.push(...sliceInlineText(parts, offset, match.index), {
      type: "element",
      tagName: "bdi",
      properties: { dir: "ltr", className: ["measurement"] },
      children: sliceInlineText(parts, match.index, end),
    });
    offset = end;
  }
  children.push(...sliceInlineText(parts, offset, text.length));
  return children;
}

export function isolateAnswerMeasurements() {
  // Work on rendered inline text so Markdown emphasis can split a measurement
  // without changing the saved answer, copied Markdown, code, or citations.
  function visit(element: Element) {
    if (isolatedElements.has(element.tagName)) return;
    const children: ElementContent[] = [];
    let inline: InlineText[] = [];
    for (const child of element.children) {
      const part = readInlineText(child);
      if (part) {
        inline.push(part);
      } else {
        children.push(...isolateMeasurements(inline), child);
        inline = [];
        if (child.type === "element") visit(child);
      }
    }
    children.push(...isolateMeasurements(inline));
    element.children = children;
  }
  return (root: Root) => {
    for (const child of root.children) {
      if (child.type === "element") visit(child);
    }
  };
}

function formatOrderedLine(line: string) {
  const first = orderedStart.exec(line);
  if (!first) return line;
  const indent = first[1];
  const content = line.slice(first[0].length);
  const inlineCode = [...content.matchAll(/(`+).*?\1/g)];
  const items = [];
  let number = westernNumber(first[2]);
  let start = 0;
  for (const match of content.matchAll(
    /\s+([0-9۰-۹٠-٩]{1,3})[.)][ \t]+(?=\S)/g,
  )) {
    if (
      westernNumber(match[1]) !== number + 1 ||
      inlineCode.some(
        (code) =>
          match.index >= code.index &&
          match.index < code.index + code[0].length,
      )
    ) {
      continue;
    }
    items.push(
      indent + number + ". " + content.slice(start, match.index).trimEnd(),
    );
    number++;
    start = match.index + match[0].length;
  }
  items.push(indent + number + ". " + content.slice(start));
  return items.join("\n");
}

export type TableCitation = { number: number; table: AnswerTable };
export type FigureCitation = { number: number; figure: AnswerFigure };

const sourceName = (name: string) =>
  name.trim().replace(/\\/g, "/").toLowerCase();

function tableCitationLink(citation: TableCitation) {
  return `[${citation.number}](#table-${citation.number})`;
}

export function formatAnswerMarkdown(
  text: string,
  streaming: boolean,
  tables: TableCitation[] = [],
  figures: FigureCitation[] = [],
) {
  // Older answers used the PDF name and page instead of a table reference.
  let clean = text.replace(
    /\[([^\[\]\n]+?\.pdf)\s*[,،]\s*(?:صفحه(?:ٔ|‌ی)?|page)\s+([0-9۰-۹٠-٩]+)\s*\](?!\()/gi,
    (original, file: string, page: string) => {
      const name = sourceName(file);
      const matches = tables.filter(({ table }) =>
        [...table.previews, ...table.values].some(
          ({ source }) =>
            source?.source_page === westernNumber(page) &&
            [source.source_pdf, source.source_document].some((candidate) => {
              if (typeof candidate !== "string") return false;
              const path = sourceName(candidate);
              return (
                path === name ||
                (!name.includes("/") && path.split("/").at(-1) === name)
              );
            }),
        ),
      );
      return matches.length === 1 ? tableCitationLink(matches[0]) : original;
    },
  );
  clean = clean.replace(
    /([ \t]*)\[\s*(?:table:([\w:-]+)|(T:[0-9۰-۹٠-٩]+))\s*\](?:\([^\n)]*\))?/gi,
    (
      _original,
      space: string,
      reference?: string,
      legacyReference?: string,
    ) => {
      const id = reference ?? westernDigits(legacyReference ?? "").toUpperCase();
      const match = tables.find(({ table }) => table.reference === id);
      return match ? space + tableCitationLink(match) : "";
    },
  );
  clean = clean.replace(
    /([ \t]*)\[\s*(?:figure:([\w:-]+)|(?:visual\s+observation\s+)?(F:[0-9۰-۹٠-٩]+)(?:\s*[,،]\s*(?:صفحه(?:ٔ|‌ی)?|page)\s+[0-9۰-۹٠-٩]+)?)\s*\](?:\([^\n)]*\))?/gi,
    (
      _original,
      space: string,
      reference?: string,
      legacyReference?: string,
    ) => {
      const id = reference ?? westernDigits(legacyReference ?? "").toUpperCase();
      const match = figures.find(({ figure }) => figure.reference === id);
      return match ? `${space}[${match.number}](#figure-${match.number})` : "";
    },
  );
  if (streaming)
    clean = clean.replace(
      /[ \t]*\[(?:[FT](?::[0-9۰-۹٠-٩]*)?|ta|tab|tabl|table(?::[\w:-]*)?|fi|fig|figu|figur|figure(?::[\w:-]*)?)?$/i,
      "",
    );
  let fence = "";
  return clean
    .split("\n")
    .map((line) => {
      const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
      if (marker) {
        if (!fence) fence = marker[1];
        else if (marker[1].startsWith(fence) && !marker[2].trim()) fence = "";
        return line;
      }
      return fence ? line : formatOrderedLine(line);
    })
    .join("\n");
}
