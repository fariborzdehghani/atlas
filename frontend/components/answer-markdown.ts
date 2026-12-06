import type { Element, ElementContent, Root, RootContent, Text } from "hast";
import { faNumber } from "./api";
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
const numberStart = String.raw`(?<![\p{L}\p{N}_.,٫٬/−-])`;
const datePart = String.raw`(?:${digit}{4}|${digit}{1,2})`;
const isoTimestamp = new RegExp(
  String.raw`(?<![\p{L}\p{N}_])${digit}{4}[-/]${digit}{2}[-/]${digit}{2}[T ]${digit}{2}:${digit}{2}(?::${digit}{2})?(?:\.${digit}+)?(?:Z| UTC|[+-]${digit}{2}:${digit}{2})?`,
  "gu",
);
const numericToken = new RegExp(
  String.raw`(?<date>${numberStart}${datePart}(?<separator>[/\-])${digit}{1,2}\k<separator>${datePart}(?![\p{L}\p{N}_/−-]))|`
  + String.raw`(?<time>${numberStart}${digit}{1,2}:${digit}{2}(?::${digit}{2})?(?![\p{L}\p{N}_:]))|`
  + String.raw`(?<measurement>${numberStart}(?<quantity>${number})[\t \u00A0\u2009\u202F]*${unit}(?:[/·]${unit})*(?![\p{L}\p{N}_/^]))|`
  + String.raw`(?<value>${numberStart}${number}(?![\p{L}\p{N}_/−-]|[.,٫٬]${digit}))`,
  "gu",
);
const inlineFormatting = new Set(["strong", "em", "del"]);
const isolatedElements = new Set(["a", "bdi", "code", "pre"]);
const persianLetter = /(?=\p{L})\p{Script=Arabic}/u;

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

function sliceInlineText(parts: InlineText[], from: number, to: number, localize = false): ElementContent[] {
  let offset = 0;
  return parts.flatMap((part): ElementContent[] => {
    const start = Math.max(0, from - offset);
    const end = Math.min(part.text.length, to - offset);
    offset += part.text.length;
    if (start >= end) return [];
    if (!localize && start === 0 && end === part.text.length) return [part.node];
    if ("children" in part) {
      return [{ ...part.node, children: sliceInlineText(part.children, start, end, localize) }];
    }
    const value = part.text.slice(start, end);
    return [{ ...part.node, value: localize ? faNumber(westernDigits(value)) : value }];
  });
}

function dateSegments(value: string, separator: string): [number, number][] | null {
  const [first, middle, last] = value.split(separator);
  const yearFirst = first.length === 4;
  if (!yearFirst && last.length !== 4) return null;
  const monthFirst = !yearFirst && westernNumber(middle) > 12;
  const month = westernNumber(monthFirst ? first : middle);
  const day = westernNumber(yearFirst ? last : monthFirst ? middle : first);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  if (yearFirst) return [[0, value.length]];
  const firstEnd = first.length;
  const middleStart = firstEnd + 1;
  const middleEnd = middleStart + middle.length;
  const firstPart: [number, number] = [0, firstEnd];
  const middlePart: [number, number] = [middleStart, middleEnd];
  return [
    [middleEnd + 1, value.length], [firstEnd, middleStart],
    monthFirst ? firstPart : middlePart, [middleEnd, middleEnd + 1],
    monthFirst ? middlePart : firstPart,
  ];
}

function solarDisplay(value: string) {
  const [stamp, year, month, day, hours, minutes, seconds, zone] =
    westernDigits(value).match(/^(\d{4})[-/](\d{2})[-/](\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z| UTC|[+-]\d{2}:\d{2})?)?$/) ?? [];
  if (!stamp || Number(year) < 1600) return null;
  const instant = new Date(`${year}-${month}-${day}T${hours ?? "00"}:${minutes ?? "00"}:${seconds ?? "00"}${zone === " UTC" ? "Z" : zone ?? "Z"}`);
  if (!Number.isFinite(instant.getTime())) return null;
  const parts = new Intl.DateTimeFormat("fa-IR-u-ca-persian", {
    timeZone: zone ? "Asia/Tehran" : "UTC",
    year: "numeric", month: "2-digit", day: "2-digit",
    ...(hours ? { hourCycle: "h23", hour: "2-digit", minute: "2-digit",
      ...(seconds ? { second: "2-digit" } : {}) } : {}),
  }).formatToParts(instant);
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value;
  const calendar = [get("year"), get("month"), get("day")].join("/");
  return hours ? `${calendar}، ${[get("hour"), get("minute"), ...(seconds ? [get("second")] : [])].join(":")}` : calendar;
}

function formatInlineNumbers(parts: InlineText[], localize: boolean, useSolarCalendar: boolean): ElementContent[] {
  const text = parts.map((part) => part.text).join("");
  const children: ElementContent[] = [];
  let offset = 0;
  const timestamps = useSolarCalendar
    ? [...text.matchAll(isoTimestamp)].filter((stamp) => solarDisplay(stamp[0]) !== null)
    : [];
  const tokens = [...text.matchAll(numericToken)].filter((token) =>
    !timestamps.some((stamp) => token.index >= stamp.index && token.index < stamp.index + stamp[0].length));
  for (const match of [...timestamps, ...tokens].sort((a, b) => a.index - b.index)) {
    const solar = useSolarCalendar && (!match.groups || match.groups.date) ? solarDisplay(match[0]) : null;
    if (!match.groups || solar) {
      children.push(...sliceInlineText(parts, offset, match.index));
      children.push(solar ? {
        type: "element", tagName: "bdi", properties: { dir: "ltr", className: ["answer-date"] },
        children: [{ type: "text", value: solar }],
      } : { type: "text", value: faNumber(westernDigits(match[0])) });
      offset = match.index + match[0].length;
      continue;
    }
    const { date, separator, time, measurement, quantity, value } = match.groups!;
    const end = match.index + match[0].length;
    const dateOrder = date && localize ? dateSegments(date, separator) : null;
    children.push(...sliceInlineText(parts, offset, match.index));
    if (dateOrder || measurement || (time && localize)) {
      const quantityEnd = match.index + (quantity?.length ?? 0);
      children.push({
        type: "element",
        tagName: "bdi",
        properties: { dir: "ltr", className: [dateOrder ? "answer-date" : time ? "answer-time" : "measurement"] },
        children: dateOrder
          ? dateOrder.flatMap(([start, finish]) =>
              sliceInlineText(parts, match.index + start, match.index + finish, true))
          : time ? sliceInlineText(parts, match.index, end, true)
          : [...sliceInlineText(parts, match.index, quantityEnd, localize),
             ...sliceInlineText(parts, quantityEnd, end)],
      });
    } else {
      children.push(...sliceInlineText(parts, match.index, end, localize && Boolean(value)));
    }
    offset = end;
  }
  children.push(...sliceInlineText(parts, offset, text.length));
  return children;
}

export function localizeAnswerNumbers({ useSolarCalendar = false } = {}) {
  // Work on rendered inline text so Markdown emphasis can split a numeric expression
  // without changing the saved answer, copied Markdown, code, or citations.
  function hasPersianText(node: RootContent): boolean {
    if (node.type === "text") return persianLetter.test(node.value);
    return node.type === "element" && !isolatedElements.has(node.tagName)
      && node.children.some(hasPersianText);
  }

  function visit(element: Element, localize: boolean) {
    if (isolatedElements.has(element.tagName)) return;
    if (localize && element.tagName === "ol") element.properties.lang = "fa";
    const children: ElementContent[] = [];
    let inline: InlineText[] = [];
    for (const child of element.children) {
      const part = readInlineText(child);
      if (part) {
        inline.push(part);
      } else {
        children.push(...formatInlineNumbers(inline, localize, useSolarCalendar), child);
        inline = [];
        if (child.type === "element") visit(child, localize);
      }
    }
    children.push(...formatInlineNumbers(inline, localize, useSolarCalendar));
    element.children = children;
  }
  return (root: Root) => {
    const localize = root.children.some(hasPersianText);
    for (const child of root.children) {
      if (child.type === "element") visit(child, localize);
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
