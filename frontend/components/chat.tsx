"use client";
import { useEffect, useLayoutEffect, useRef, useState, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUp,
  ArrowUpLeft,
  Paperclip,
  Square,
  Globe2,
  BookOpen,
  Copy,
  Check,
  RotateCcw,
  Pencil,
  ChevronDown,
  ArrowDown,
  FileText,
  X,
  SlidersHorizontal,
  MoreHorizontal,
  Download,
  ExternalLink,
  Trash2,
  ListTree,
  MessageSquareText,
} from "lucide-react";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { api, chatStream, faNumber } from "./api";
import { observeChatInsets } from "./chat-layout";
import { attachmentDownloadUrl, attachmentTypes, getAttachment, uploadAttachment, type AttachmentFile, type UploadedAttachment } from "./attachments";
import { useApp } from "./context";
import {
  ChunkPopup, FigureAsset, FigurePopup, TablePopup, type AnswerFigure,
} from "./chat-popups";
import { ResearchHistory, ResearchProgress } from "./research-history";
import { formatAnswerMarkdown, isolateAnswerMeasurements, linkPassageCitations } from "./answer-markdown";
import {
  AnswerEvidence,
  groupAnswerTables,
  tableTitle,
  type AnswerTable,
  type AnswerTableAsset,
} from "./answer-evidence";
import { RetrievalModeSelect } from "./retrieval-mode-select";
import { StudioCard, StudioPicker, StudioTranscript, studioFormats, type StudioKind, type StudioRevisionTarget } from "./studio";
import {
  Brand,
  SelectField,
  Spinner,
  Skeleton,
  Confirm,
  ThemeToggle,
} from "./ui";
export type ChatMessage = {
  id: string;
  role: string;
  content: string;
  attributes: any;
};
type ChatMode = "legacy" | "agent";
const DEFAULT_CHAT_MODE: ChatMode = "agent";

export function MessageView({
  message,
  busy = false,
  status = "",
  researchOpen,
  onResearch,
  onEdit,
  onRetry,
  onStudioRevision,
  studioRevisionActive = false,
  studioModel,
}: {
  message: ChatMessage;
  busy?: boolean;
  status?: string;
  researchOpen: boolean;
  onResearch: (trigger: HTMLButtonElement) => void;
  onEdit?: (message: ChatMessage) => void;
  onRetry?: (message: ChatMessage) => void;
  onStudioRevision?: (target: StudioRevisionTarget) => void;
  studioRevisionActive?: boolean;
  studioModel?: { id: string; name: string };
}) {
  const [copied, setCopied] = useState(false),
    [sourcesOpen, setSourcesOpen] = useState(false),
    [selectedSource, setSelectedSource] = useState<any>(null);
  const [selectedTable, setSelectedTable] = useState<AnswerTable | null>(null);
  const [selectedFigure, setSelectedFigure] = useState<AnswerFigure | null>(null);
  const entries = message.attributes?.research || [];
  const replyStatus = message.attributes?.status;
  const isReplyActive =
    busy && !["complete", "error", "stopped"].includes(replyStatus);
  const showResearchLabel = isReplyActive && !message.content &&
    !entries.some((entry: { kind: string }) => entry.kind === "answer");
  const sources = message.attributes?.sources || [];
  const assets =
    isReplyActive && message.attributes?.chat_mode === "agent"
      ? []
      : message.attributes?.assets || [];
  const figures: AnswerFigure[] = assets.filter(
    (asset: any) => asset.kind === "figure" && asset.reference,
  );
  const tableAssets: AnswerTableAsset[] = assets.filter(
    (asset: any) => asset.kind === "table" || asset.kind === "value",
  );
  const tables = groupAnswerTables(tableAssets);
  const lastSourceNumber = sources.reduce(
    (last: number, source: { number: number }) =>
      Number.isInteger(source.number) ? Math.max(last, source.number) : last,
    0,
  );
  const tableCitations = tables
    .filter((table) => table.reference)
    .map((table, index) => ({ number: lastSourceNumber + index + 1, table }));
  const figureCitations = figures.map((figure, index) => ({
    number: lastSourceNumber + tableCitations.length + index + 1,
    figure,
  }));
  const answerText =
    message.role === "assistant"
      ? formatAnswerMarkdown(
          message.content,
          isReplyActive || ["error", "stopped"].includes(replyStatus),
          tableCitations,
          figureCitations,
        )
      : message.content;
  const content = linkPassageCitations(answerText, sources);
  async function copyMessage() {
    const text = message.role === "assistant"
      ? answerText.replace(/\[(\d+)\]\(#(?:table|figure)-\d+\)/g, "[$1]")
      : answerText;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }
  if (message.role === "user") {
    const files: AttachmentFile[] = message.attributes?.attachment_files ?? [];
    const unavailable = (message.attributes?.attachments?.length ?? 0) - files.length;
    return (
      <div className="message message-user">
        <div className="user-bubble">
          <p dir="auto">{message.content}</p>
          {files.map(({ id, filename }) => (
            <a
              key={id}
              className="message-attachment"
              href={attachmentDownloadUrl(id)}
              aria-label={"دانلود " + filename}
            >
              <Download size={14} aria-hidden="true" />
              <bdi>{filename}</bdi>
            </a>
          ))}
          {unavailable > 0 && (
            <small>
              <Paperclip size={13} />
              {faNumber(unavailable)} پیوست در دسترس نیست
            </small>
          )}
          {message.attributes?.artifact && (
            <small>{studioFormats[message.attributes.artifact as StudioKind].label}</small>
          )}
        </div>
        <div className="user-message-actions">
          {onEdit && <button
            className="icon-button"
            disabled={busy}
            onClick={() => onEdit(message)}
            aria-label="ویرایش پیام"
          >
            <Pencil size={15} />
          </button>}
          {message.content && (
            <button
              className="icon-button"
              onClick={copyMessage}
              aria-label="کپی پیام"
              title={copied ? "پیام کپی شد" : "کپی پیام"}
            >
              {copied ? <Check size={15} /> : <Copy size={15} />}
            </button>
          )}
        </div>
      </div>
    );
  }
  if (message.attributes?.studio)
    return (
      <article className="message message-assistant">
        {onStudioRevision ? (
          <StudioCard key={message.attributes.studio.id} initial={message.attributes.studio}
            onRevise={onStudioRevision} revisionActive={studioRevisionActive} selectedModel={studioModel} />
        ) : <StudioTranscript job={message.attributes.studio} />}
      </article>
    );
  return (
    <article className="message message-assistant">
      {selectedSource && (
        <ChunkPopup
          source={selectedSource}
          onClose={() => setSelectedSource(null)}
        />
      )}
      {selectedTable && (
        <TablePopup table={selectedTable} onClose={() => setSelectedTable(null)} />
      )}
      {selectedFigure && (
        <FigurePopup asset={selectedFigure} onClose={() => setSelectedFigure(null)} />
      )}
      <ResearchProgress
        entries={entries}
        busy={isReplyActive}
        status={status}
        hasAnswerText={Boolean(message.content)}
      />
      {content && (
        <div className="markdown" dir="auto">
          <Markdown
            remarkPlugins={[remarkGfm]}
            rehypePlugins={[isolateAnswerMeasurements]}
            components={{
              a: ({ href, children }) => {
                const figure = href?.startsWith("#figure-")
                  ? figureCitations.find(({ number }) => number === +href.slice(8))
                  : undefined;
                if (figure) {
                  return (
                    <button
                      type="button"
                      className="citation"
                      onClick={() => setSelectedFigure(figure.figure)}
                      title={figure.figure.title}
                      aria-label={"مشاهده تصویر منبع " + faNumber(figure.number)}
                    >
                      {faNumber(figure.number)}
                    </button>
                  );
                }
                const citation = href?.startsWith("#table-")
                  ? tableCitations.find(({ number }) => number === +href.slice(7))
                  : undefined;
                if (citation) {
                  return (
                    <button
                      type="button"
                      className="citation"
                      onClick={() => setSelectedTable(citation.table)}
                      title={tableTitle(citation.table)}
                      aria-label={"مشاهده جدول منبع " + faNumber(citation.number)}
                    >
                      {faNumber(citation.number)}
                    </button>
                  );
                }
                const source = href?.startsWith("#source-")
                  ? sources.find((s: any) => s.number === +href.slice(8))
                  : null;
                return source ? (
                  <button
                    onClick={() => setSelectedSource(source)}
                    className="citation"
                    title={source.source_title || source.title}
                    aria-label={"مشاهده منبع " + faNumber(source.number)}
                  >
                    {faNumber(source.number)}
                  </button>
                ) : (
                  <a href={href} target="_blank" rel="noreferrer">
                    {children}
                  </a>
                );
              },
              table: ({ children }) => (
                <div className="table-scroll">
                  <table>{children}</table>
                </div>
              ),
            }}
          >
            {content}
          </Markdown>
        </div>
      )}
      {figures.length > 0 && (
        <div className="figure-gallery">
          {figures.map((asset) => (
            <FigureAsset
              key={asset.reference}
              asset={asset}
              onOpen={() => setSelectedFigure(asset)}
            />
          ))}
        </div>
      )}
      <AnswerEvidence tables={tables} />
      {message.attributes?.error && (
        <div className="error-box">{message.attributes.error}</div>
      )}
      {!isReplyActive && sources.length > 0 && (
        <div className="sources-section">
          <button
            className="sources-toggle"
            onClick={() => setSourcesOpen(!sourcesOpen)}
          >
            <span className="source-stack">
              <FileText size={14} />
              <FileText size={14} />
            </span>
            {faNumber(sources.length)} قطعه متن بازیابی‌شده
            <ChevronDown size={14} className={sourcesOpen ? "rotate" : ""} />
          </button>
          {sourcesOpen && (
            <div className="source-grid">
              {sources.map((source: any) => (
                <div
                  className="source-entry"
                  key={source.chunk_id || source.number}
                >
                  <button
                    onClick={() => setSelectedSource(source)}
                    className="source-card"
                  >
                    <span>{faNumber(source.number)}</span>
                    <div>
                      <strong>{source.source_title || source.title}</strong>
                      <small>
                        {source.site || "سند سازمانی"}
                        {source.page ? " · صفحه " + faNumber(source.page) : ""}
                      </small>
                    </div>
                    <FileText size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      {(entries.length > 0 ||
        (!busy &&
          (message.content || ["stopped", "error"].includes(replyStatus)))) && (
        <div className="message-actions">
          {entries.length > 0 && (
            <button
              className={showResearchLabel ? "research-trigger" : "icon-button"}
              aria-label={showResearchLabel ? "مشاهده جزییات" : "روند بررسی"}
              title={showResearchLabel ? "مشاهده جزییات" : "روند بررسی"}
              aria-haspopup="dialog"
              aria-expanded={researchOpen}
              aria-controls={researchOpen ? "research-panel" : undefined}
              onClick={(event) => onResearch(event.currentTarget)}
            >
              <ListTree size={16} />
              {showResearchLabel && <span>مشاهده جزییات</span>}
            </button>
          )}
          {!busy && message.content && (
            <button
              className="icon-button"
              aria-label="کپی پاسخ"
              title="کپی پاسخ"
              onClick={copyMessage}
            >
              {copied ? <Check size={16} /> : <Copy size={16} />}
            </button>
          )}
          {!busy && onRetry && (
            <button
              className="icon-button"
              aria-label="تولید دوباره پاسخ"
              title="تولید دوباره"
              onClick={() => onRetry(message)}
            >
              <RotateCcw size={16} />
            </button>
          )}
          {!busy && replyStatus === "stopped" && (
            <small>تولید پاسخ متوقف شد</small>
          )}
        </div>
      )}
    </article>
  );
}
function Chat() {
  const app = useApp(),
    params = useSearchParams(),
    router = useRouter();
  const [messages, setMessages] = useState<ChatMessage[]>([]),
    [input, setInput] = useState(""),
    [model, setModel] = useState(""),
    [knowledge, setKnowledge] = useState(true),
    [chatMode, setChatMode] = useState<ChatMode>(DEFAULT_CHAT_MODE),
    [studioKind, setStudioKind] = useState<StudioKind | null>(null),
    [revision, setRevision] = useState<StudioRevisionTarget | null>(null),
    [revisionInput, setRevisionInput] = useState(""),
    [revisionSending, setRevisionSending] = useState(false),
    [busy, setBusy] = useState(false),
    [loading, setLoading] = useState(false),
    [status, setStatus] = useState(""),
    [error, setError] = useState(""),
    [editing, setEditing] = useState<string | null>(null),
    [attachments, setAttachments] = useState<UploadedAttachment[]>([]),
    [uploading, setUploading] = useState(false),
    [researchMessageId, setResearchMessageId] = useState<string | null>(null),
    [atBottom, setAtBottom] = useState(true);
  const current = useRef<string | null>(null),
    abort = useRef<AbortController | null>(null),
    chatPage = useRef<HTMLDivElement>(null),
    scroller = useRef<HTMLDivElement>(null),
    composerArea = useRef<HTMLDivElement>(null),
    pinnedToEnd = useRef(true),
    textarea = useRef<HTMLTextAreaElement>(null),
    fileInput = useRef<HTMLInputElement>(null),
    researchTrigger = useRef<HTMLButtonElement>(null),
    answerId = useRef(""),
    generation = useRef(0);
  const target = params.get("new") ? null : params.get("c");
  const researchMessage = messages.find(
    (message) => message.id === researchMessageId && message.attributes?.research?.length,
  );
  function closeResearch() {
    setResearchMessageId(null);
    researchTrigger.current?.focus({ preventScroll: true });
  }
  useEffect(() => {
    if (!model && app.defaultModel) setModel(app.defaultModel);
  }, [app.defaultModel, model]);
  useEffect(() => {
    if (target === current.current && !params.get("new")) return;
    generation.current++;
    abort.current?.abort();
    current.current = target;
    setBusy(false);
    setEditing(null);
    setInput("");
    setKnowledge(true);
    setStudioKind(null);
    setRevision(null);
    setRevisionInput("");
    setRevisionSending(false);
    setAttachments([]);
    setResearchMessageId(null);
    setError("");
    if (!target) {
      setChatMode(DEFAULT_CHAT_MODE);
      setLoading(false);
      setMessages([]);
      return;
    }
    setLoading(true);
    api("/conversations/" + target)
      .then((d) => {
        if (current.current !== target) return;
        const savedMessages: ChatMessage[] = d.messages;
        const lastReply = savedMessages.findLast(
          (message) => message.role === "assistant",
        );
        setChatMode(
          lastReply
            ? lastReply.attributes?.chat_mode === "agent"
              ? "agent"
              : "legacy"
            : DEFAULT_CHAT_MODE,
        );
        setMessages(savedMessages);
      })
      .catch((e) => {
        if (current.current === target) setError(e.message);
      })
      .finally(() => {
        if (current.current === target) setLoading(false);
      });
  }, [target, params.toString()]);
  useLayoutEffect(() => {
    const page = chatPage.current;
    const scroll = scroller.current;
    const composer = composerArea.current;
    if (!page || !scroll || !composer) return;

    return observeChatInsets(page, scroll, composer, () => {
      if (pinnedToEnd.current)
        scroll.scrollTo({ top: scroll.scrollHeight, behavior: "instant" });
    });
  }, []);
  useEffect(() => {
    const scroll = scroller.current;
    if (atBottom && scroll && messages.length > 0)
      scroll.scrollTo({
        top: scroll.scrollHeight,
        behavior: busy ? "instant" : "smooth",
      });
  }, [messages, status, busy, atBottom, researchMessageId]);
  useEffect(() => {
    if (textarea.current) {
      textarea.current.style.height = "auto";
      textarea.current.style.height =
        Math.min(textarea.current.scrollHeight, 180) + "px";
    }
  }, [input, revisionInput, revision]);
  useEffect(() => {
    const fn = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        abort.current?.abort();
        current.current = null;
        setMessages([]);
        setInput("");
        router.push("/?new=" + Date.now());
        textarea.current?.focus();
      }
    };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [router]);
  useEffect(() => () => abort.current?.abort(), []);
  function updateReply(fn: (message: ChatMessage) => ChatMessage) {
    const replyId = answerId.current;
    setMessages((prev) => prev.map((m) => (m.id === replyId ? fn(m) : m)));
  }
  async function sendRevision() {
    const note = revisionInput.trim();
    if (!revision || !note || revisionSending) return;
    const conversationId = current.current;
    setRevisionSending(true);
    setError("");
    try {
      await revision.submit(note);
      if (current.current === conversationId) {
        setRevision(null);
        setRevisionInput("");
      }
    } catch (error) {
      if (current.current === conversationId) {
        setError(error instanceof Error ? error.message : "درخواست اصلاح ارسال نشد.");
      }
    } finally {
      if (current.current === conversationId) setRevisionSending(false);
    }
  }
  function sendFromComposer() {
    return revision ? sendRevision() : send();
  }

  async function send(text = input, extra: any = {}) {
    if (busy || loading || revisionSending || (!text.trim() && !extra.retry_message_id)) return;
    const run = ++generation.current;
    setError("");
    setBusy(true);
    setStatus("در حال آماده‌سازی…");
    setAtBottom(true);
    const controller = new AbortController();
    abort.current = controller;
    let id = current.current;
    try {
      if (!id) {
        const c = await api<{ id: string; title: string }>("/conversations", {
          method: "POST",
          body: JSON.stringify({}),
        });
        app.addConversation(c);
        if (generation.current !== run) return;
        controller.signal.throwIfAborted();
        id = c.id;
        current.current = id;
        // Update the shareable URL without navigating during the active stream.
        window.history.replaceState(null, "", "?c=" + encodeURIComponent(id));
      }
      app.setActiveReply({ conversationId: id, controller });
      const request = {
        message: text,
        model_id: model || undefined,
        knowledge,
        mode: chatMode,
        attachments: attachments.map((a) => a.id),
        ...(app.studioEnabled && studioKind && !extra.retry_message_id ? { artifact: studioKind } : {}),
        ...extra,
      };
      if (editing) request.edit_message_id = editing;
      let next = [...messages];
      const editId = editing || extra.retry_message_id;
      if (editId) {
        let index = next.findIndex((m) => m.id === editId);
        if (extra.retry_message_id) index--;
        next = next.slice(0, Math.max(0, index));
      }
      const qid = "q-" + Date.now(),
        aid = "a-" + Date.now();
      answerId.current = aid;
      if (!extra.retry_message_id)
        next.push({
          id: qid,
          role: "user",
          content: text,
          attributes: {
            attachments: request.attachments,
            attachment_files: attachments.map(({ id, filename }) => ({ id, filename })),
            artifact: request.artifact,
            knowledge: request.knowledge,
          },
        });
      else {
        const original =
          messages[
            messages.findIndex((m) => m.id === extra.retry_message_id) - 1
          ];
        if (original) next.push(original);
      }
      next.push({
        id: aid,
        role: "assistant",
        content: "",
        attributes: {
          sources: [],
          assets: [],
          research: [],
          chat_mode: chatMode,
          status: "streaming",
        },
      });
      setMessages(next);
      setResearchMessageId((selected) =>
        next.some((message) => message.id === selected) ? selected : null,
      );
      setInput("");
      setEditing(null);
      setStudioKind(null);
      setAttachments([]);
      await chatStream(id, request, controller.signal, (kind, data) => {
        if (generation.current !== run) return;
        if (kind === "meta") {
          const oldAnswerId = answerId.current;
          answerId.current = data.answer_id;
          setResearchMessageId((selected) =>
            selected === oldAnswerId ? data.answer_id : selected,
          );
          setMessages((prev) =>
            prev.map((m) =>
              m.id === qid
                ? { ...m, id: data.question_id }
                : m.id === oldAnswerId
                  ? { ...m, id: data.answer_id }
                  : m,
            ),
          );
          app.refreshConversations();
        }
        if (kind === "token")
          updateReply((m) => ({ ...m, content: m.content + data.text }));
        if (kind === "sources")
          updateReply((m) => ({
            ...m,
            attributes: { ...m.attributes, ...data },
          }));
        if (kind === "asset")
          updateReply((m) => ({
            ...m,
            attributes: {
              ...m.attributes,
              assets: [...(m.attributes.assets || []), data],
            },
          }));
        if (kind === "studio")
          updateReply((m) => ({
            ...m,
            attributes: { ...m.attributes, studio: data, status: "complete" },
          }));
        if (kind === "status") setStatus(data.text);
        if (kind === "activity")
          updateReply((m) => {
            const entries = [...(m.attributes.research || [])];
            const index = entries.findIndex(
              (entry: any) => entry.id === data.id,
            );
            if (index === -1) entries.push(data);
            else entries[index] = data;
            return { ...m, attributes: { ...m.attributes, research: entries } };
          });
        if (kind === "done")
          updateReply((m) => ({
            ...m,
            attributes: { ...m.attributes, status: "complete" },
          }));
        if (kind === "error")
          updateReply((m) => ({
            ...m,
            attributes: {
              ...m.attributes,
              error: data.message,
              status: "error",
            },
          }));
      });
    } catch (e: any) {
      if (generation.current !== run) return;
      if (e.name === "AbortError")
        updateReply((m) => ({
          ...m,
          attributes: { ...m.attributes, status: "stopped" },
        }));
      else {
        setError(e.message);
        updateReply((m) => ({
          ...m,
          attributes: { ...m.attributes, status: "error", error: e.message },
        }));
      }
    } finally {
      app.setActiveReply((active) =>
        active?.controller === controller ? null : active,
      );
      if (generation.current === run) {
        updateReply((m) => ({
          ...m,
          attributes: {
            ...m.attributes,
            status:
              m.attributes.status === "streaming"
                ? "stopped"
                : m.attributes.status,
            research: (m.attributes.research || []).map((entry: any) =>
              entry.state === "running"
                ? {
                    ...entry,
                    state:
                      m.attributes.status === "error" ? "error" : "stopped",
                    elapsed_ms: Math.max(
                      0,
                      Date.now() - new Date(entry.started_at).getTime(),
                    ),
                  }
                : entry,
            ),
          },
        }));
        setBusy(false);
        setStatus("");
      }
      app.refreshConversations();
      if (!document.activeElement?.closest("#research-panel")) {
        textarea.current?.focus();
      }
    }
  }
  async function attach(file: File) {
    setUploading(true);
    try {
      const doc = await uploadAttachment(file);
      setAttachments((prev) => [...prev, doc]);
      let ready = doc;
      for (
        let i = 0;
        i < 90 && ready.status !== "ready" && ready.status !== "failed";
        i++
      ) {
        await new Promise((r) => setTimeout(r, 1500));
        ready = await getAttachment(doc.id);
        setAttachments((prev) =>
          prev.map((a) => (a.id === doc.id ? ready : a)),
        );
      }
      if (ready.status === "failed") app.notify(ready.error || "پردازش پیوست ناموفق بود.", true);
    } catch (e: any) {
      app.notify(e.message, true);
    } finally {
      setUploading(false);
    }
  }
  const isHome = !loading && messages.length === 0;

  function startFromKnowledge(prompt: string) {
    setKnowledge(true);
    setInput(prompt);
    textarea.current?.focus();
  }

  return (
    <div
      ref={chatPage}
      className={"chat-page" + (isHome ? " chat-page-home" : "") +
        (researchMessage ? " chat-page-with-research" : "")}
    >
      <header className="chat-topbar">
        <div className="model-picker">
          <SelectField
            label="مدل گفت‌وگو"
            value={model}
            onChange={setModel}
            options={app.models.map((m) => ({ value: m.id, label: m.name }))}
            placeholder={app.models.length ? "انتخاب مدل" : "انتخاب مدل"}
          />
          <span className="workspace-badge">
            <span />
            فضای کاری سازمانی
          </span>
        </div>
        <div className="chat-top-actions">
          <Link
            className="icon-button"
            title="تنظیمات"
            aria-label="تنظیمات"
            href={app.user?.role === "admin" ? "/admin/" : "/account/"}
          >
            <SlidersHorizontal size={19} />
          </Link>
          {current.current && (
            <Dropdown.Root dir="rtl">
              <Dropdown.Trigger
                className="icon-button"
                aria-label="گزینه‌های گفت‌وگو"
              >
                <MoreHorizontal size={22} />
              </Dropdown.Trigger>
              <Dropdown.Portal>
                <Dropdown.Content className="dropdown-menu" align="end">
                  <Dropdown.Item asChild>
                    <Link
                      className="dropdown-item"
                      href={"/conversation/?id=" + current.current}
                    >
                      <Pencil size={16} />
                      مدیریت گفت‌وگو
                    </Link>
                  </Dropdown.Item>
                </Dropdown.Content>
              </Dropdown.Portal>
            </Dropdown.Root>
          )}
          <ThemeToggle />
        </div>
      </header>
      <div
        className="chat-scroll"
        ref={scroller}
        onScroll={() => {
          const el = scroller.current;
          if (!el) return;
          const distanceFromEnd = el.scrollHeight - el.scrollTop - el.clientHeight;
          pinnedToEnd.current = distanceFromEnd < 2;
          setAtBottom(distanceFromEnd < 120);
        }}
      >
        {loading ? (
          <Skeleton variant="chat" />
        ) : messages.length === 0 ? (
          <div className="welcome">
            <div className="welcome-mark">
              <Brand small />
            </div>
            <h1>از دانش سازمانی بپرسید</h1>
            <p>از منابع شرکت پاسخ زنده و گزارش مستند بگیرید.</p>
            <div className="welcome-actions">
              <button type="button" className="welcome-action" onClick={() =>
                startFromKnowledge("از منابع شرکت به این پرسش پاسخ بده و به منابع اصلی ارجاع بده: ")
              }>
                <MessageSquareText size={20} aria-hidden="true" />
                <span><strong>پاسخ زنده</strong><small>پرسش از منابع شرکت</small></span>
                <ArrowUpLeft className="welcome-action-arrow" size={14} aria-hidden="true" />
              </button>
              <button type="button" className="welcome-action" onClick={() =>
                startFromKnowledge("از منابع شرکت یک گزارش مستند با خلاصهٔ اجرایی و یافته‌های اصلی تهیه کن. موضوع: ")
              }>
                <FileText size={20} aria-hidden="true" />
                <span><strong>گزارش مستند</strong><small>جمع‌بندی در گفت‌وگو</small></span>
                <ArrowUpLeft className="welcome-action-arrow" size={14} aria-hidden="true" />
              </button>
              <Link href="/knowledge/" className="welcome-action">
                <BookOpen size={20} aria-hidden="true" />
                <span><strong>منابع دانش</strong><small>پایگاه‌های در دسترس شما</small></span>
                <ArrowUpLeft className="welcome-action-arrow" size={14} aria-hidden="true" />
              </Link>
            </div>
          </div>
        ) : (
          <div className="messages">
            {messages.map((m, i) => (
              <MessageView
                key={m.id}
                message={m}
                busy={busy && i === messages.length - 1}
                status={status}
                researchOpen={researchMessage === m}
                onResearch={(trigger) => {
                  if (researchMessage === m) {
                    closeResearch();
                  } else {
                    researchTrigger.current = trigger;
                    setResearchMessageId(m.id);
                  }
                }}
                onStudioRevision={app.studioEnabled ? (target) => {
                  setRevision(target);
                  setRevisionInput("");
                  setError("");
                  textarea.current?.focus();
                } : undefined}
                studioRevisionActive={Boolean(revision) || busy}
                studioModel={app.models.find((option) => option.id === model)}
                onEdit={(m) => {
                  if (revisionSending) return;
                  setRevision(null);
                  setRevisionInput("");
                  setEditing(m.id);
                  setInput(m.content);
                  setStudioKind(app.studioEnabled ? m.attributes?.artifact || null : null);
                  if (m.attributes?.artifact) {
                    setKnowledge(m.attributes.knowledge ?? true);
                    setChatMode(m.attributes.mode === "legacy" ? "legacy" : "agent");
                    const files: AttachmentFile[] = m.attributes.attachment_files ?? [];
                    setAttachments(
                      (m.attributes.attachments || []).map((id: string) => ({
                        id, filename: files.find((file) => file.id === id)?.filename ?? "پیوست پیام", status: "ready",
                      })),
                    );
                  }
                  textarea.current?.focus();
                }}
                onRetry={(m) => send("", { retry_message_id: m.id })}
              />
            ))}
          </div>
        )}
      </div>
      {!atBottom && messages.length > 0 && (
        <button
          className="scroll-bottom icon-button"
          aria-label="رفتن به آخر گفت‌وگو"
          onClick={() => {
            const scroll = scroller.current;
            setAtBottom(true);
            scroll?.scrollTo({ top: scroll.scrollHeight, behavior: "smooth" });
          }}
        >
          <ArrowDown size={18} />
        </button>
      )}
      <div className="composer-area" ref={composerArea}>
        {!app.models.length && (
          <div className="connection-notice">
            <span>برای شروع گفت‌وگو، اتصال مدل باید تنظیم شود.</span>
            {app.user?.role === "admin" && (
              <Link href="/admin/connections/">
                تنظیم اتصال <ExternalLink size={13} />
              </Link>
            )}
          </div>
        )}
        {error && (
          <div className="composer-error" role="alert">
            {error}
            <button onClick={() => setError("")} aria-label="بستن خطا">
              <X size={15} />
            </button>
          </div>
        )}
        <div className={"composer " + (editing || revision ? "composer-editing" : "")}>
          {revision && (
            <div className="editing-banner studio-revision-banner">
              <Pencil size={14} aria-hidden="true" />
              <span>اصلاح پیش‌نویس: <bdi>{revision.title}</bdi></span>
              <button type="button" disabled={revisionSending} onClick={() => {
                setRevision(null);
                setRevisionInput("");
                setError("");
              }}>انصراف</button>
            </div>
          )}
          {editing && !revision && (
            <div className="editing-banner">
              <Pencil size={14} />
              ویرایش پیام؛ پاسخ‌های بعدی جایگزین می‌شوند.
              <button
                onClick={() => {
                  setEditing(null);
                  setInput("");
                  setStudioKind(null);
                }}
              >
                انصراف
              </button>
            </div>
          )}
          {!revision && attachments.length > 0 && (
            <div className="attachment-list">
              {attachments.map((a) => (
                <div className="attachment-chip" key={a.id}>
                  <FileText size={16} />
                  <span>
                    {a.filename}
                    <small>
                      {a.status === "ready"
                        ? "آماده"
                        : a.status === "failed"
                          ? "خطا در پردازش"
                          : "در حال پردازش…"}
                    </small>
                  </span>
                  <button
                    aria-label="حذف پیوست"
                    onClick={() =>
                      setAttachments((prev) =>
                        prev.filter((x) => x.id !== a.id),
                      )
                    }
                  >
                    <X size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <textarea
            ref={textarea}
            value={revision ? revisionInput : input}
            onChange={(e) => (revision ? setRevisionInput : setInput)(e.target.value)}
            placeholder={revision ? "تغییرهایی را که در پیش‌نویس می‌خواهید بنویسید…" :
              studioKind ? "موضوع، مخاطب و خواستهٔ خود را بنویسید…" : "پرسش خود را بنویسید…"}
            aria-label={revision ? "درخواست اصلاح پیش‌نویس" : "پیام شما"}
            maxLength={revision ? 4000 : 30000}
            readOnly={revisionSending}
            rows={1}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing
              ) {
                e.preventDefault();
                void sendFromComposer();
              }
            }}
          />
          <div className="composer-tools">
            {revision ? <span className="studio-revision-hint">اصلاح پیش‌نویس در همین گفت‌وگو</span> : <div>
              <input
                ref={fileInput}
                type="file"
                hidden
                accept={attachmentTypes}
                onChange={(e) => {
                  if (e.target.files?.[0]) attach(e.target.files[0]);
                  e.target.value = "";
                }}
              />
              <button
                className="icon-button"
                aria-label="پیوست فایل"
                title="پیوست فایل"
                disabled={busy || uploading || attachments.length >= 10}
                onClick={() => fileInput.current?.click()}
              >
                {uploading ? <Spinner /> : <Paperclip size={21} />}
              </button>
              <button
                className={"knowledge-toggle " + (knowledge ? "selected" : "")}
                onClick={() => setKnowledge(!knowledge)}
                aria-pressed={knowledge}
                disabled={busy || loading}
              >
                <BookOpen size={16} />
                {knowledge ? "دانش سازمانی" : "دانش سازمانی خاموش"}
              </button>
              <RetrievalModeSelect
                value={chatMode}
                disabled={busy}
                onChange={setChatMode}
              />
              {app.studioEnabled && (
                <StudioPicker value={studioKind} onChange={setStudioKind} disabled={busy} />
              )}
            </div>}
            {busy ? (
              <button
                className="send-button stop-button"
                aria-label="توقف تولید پاسخ"
                onClick={() => abort.current?.abort()}
              >
                <Square size={15} fill="currentColor" />
              </button>
            ) : (
              <button
                className="send-button"
                aria-label={revision ? "ارسال درخواست اصلاح" : "ارسال پیام"}
                disabled={revision ? !revisionInput.trim() || revisionSending :
                  !input.trim() || !app.models.length || uploading || attachments.some((a) => a.status !== "ready")}
                onClick={() => void sendFromComposer()}
              >
                {revisionSending ? <Spinner /> : <ArrowUp size={22} />}
              </button>
            )}
          </div>
        </div>
        <p className="composer-footnote">
          اطلاعات مهم را با منابع اصلی تطبیق دهید.{" "}
          <span>Enter برای ارسال · Shift + Enter برای خط جدید</span>
        </p>
      </div>
      {researchMessage && (
        <ResearchHistory
          key={researchMessage.id}
          entries={researchMessage.attributes.research}
          busy={busy && researchMessage.id === answerId.current}
          status={researchMessage.attributes.status}
          onClose={closeResearch}
        />
      )}
    </div>
  );
}
export default function ChatPage() {
  return (
    <Suspense fallback={<Skeleton variant="chat" />}>
      <Chat />
    </Suspense>
  );
}
