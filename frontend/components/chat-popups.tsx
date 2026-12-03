"use client";
import { ReactNode, useEffect, useId, useRef, useState } from "react";
import {
  Download,
  X,
  FileText,
  ImageIcon,
  Expand,
  Info,
  ChevronDown,
  Table2,
} from "lucide-react";
import { API, faNumber } from "./api";
import { TableEvidence, tableTitle, type AnswerTable } from "./answer-evidence";

function Popup({
  title,
  onClose,
  children,
  subtitle,
  icon,
  wide = false,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  subtitle?: string;
  icon?: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={"evidence-popup" + (wide ? " evidence-popup-wide" : "")}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="evidence-popup-inner" dir="rtl">
        <header>
          <div className="evidence-heading">
            <span className="evidence-heading-icon">
              {icon || <FileText size={20} />}
            </span>
            <div>
              <h2 id={titleId}>{title}</h2>
              {subtitle && <p dir="auto">{subtitle}</p>}
            </div>
          </div>
          <button className="icon-button" aria-label="بستن" onClick={onClose}>
            <X size={20} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}

export type AnswerFigure = {
  reference: string;
  title: string;
  source?: string;
  page?: number;
};

const figureUrl = (asset: AnswerFigure) =>
  API + "/api/assets/" + encodeURIComponent(asset.reference) + "/image";

export function FigureAsset({
  asset,
  onOpen,
}: {
  asset: AnswerFigure;
  onOpen: () => void;
}) {
  return (
    <figure className="figure-card figure-thumbnail">
      <button
        className="figure-preview-button"
        onClick={onOpen}
        aria-label={"نمایش بزرگ تصویر: " + asset.title}
      >
        <img src={figureUrl(asset)} alt={asset.title} loading="lazy" />
        <span className="figure-preview-action">
          <Expand size={14} /> بزرگ‌نمایی
        </span>
      </button>
      <figcaption>
        <strong>{asset.title}</strong>
        <div className="figure-caption-meta">
          <span dir="auto">{asset.source}</span>
          {asset.page && (
            <span className="figure-page">صفحه {faNumber(asset.page)}</span>
          )}
        </div>
      </figcaption>
    </figure>
  );
}

export function FigurePopup({
  asset,
  onClose,
}: {
  asset: AnswerFigure;
  onClose: () => void;
}) {
  const url = figureUrl(asset);
  return (
    <Popup
      title={asset.title}
      subtitle={asset.source}
      icon={<ImageIcon size={20} />}
      wide
      onClose={onClose}
    >
      <div className="figure-viewer">
        <img src={url} alt={asset.title} />
      </div>
      <footer>
        {asset.source}
        {asset.page ? " · صفحه " + faNumber(asset.page) : ""}
        <a href={url} download>
          <Download size={16} /> دریافت تصویر اصلی
        </a>
      </footer>
    </Popup>
  );
}

export function TablePopup({
  table,
  onClose,
}: {
  table: AnswerTable;
  onClose: () => void;
}) {
  return (
    <Popup
      title={tableTitle(table)}
      icon={<Table2 size={20} />}
      onClose={onClose}
    >
      <div className="table-popup">
        <TableEvidence table={table} />
      </div>
    </Popup>
  );
}

export function ChunkPopup({
  source,
  onClose,
}: {
  source: any;
  onClose: () => void;
}) {
  const score =
    typeof source.score === "number" ? source.score.toFixed(6) : "ثبت نشده";
  const content = source.content ?? source.excerpt;
  return (
    <Popup
      title={"قطعه متن " + faNumber(source.number)}
      subtitle={source.source_title || source.title}
      onClose={onClose}
    >
      <div className="chunk-summary">
        <div>
          <span>صفحه</span>
          <strong>{source.page ? faNumber(source.page) : "ثبت نشده"}</strong>
        </div>
        <div>
          <span>امتیاز بازیابی</span>
          <strong dir="auto">{score}</strong>
        </div>
        {source.site && (
          <div>
            <span>سایت</span>
            <strong dir="auto">{source.site}</strong>
          </div>
        )}
      </div>
      {source.equipment?.length > 0 && (
        <p className="chunk-equipment">
          <span>تجهیز</span>
          <bdi>{source.equipment.join(", ")}</bdi>
        </p>
      )}
      {content ? (
        <section className="chunk-text-section">
          <h3>
            <FileText size={15} /> متن بازیابی‌شده
          </h3>
          <div className="chunk-content" dir="auto">
            {content}
          </div>
        </section>
      ) : (
        <div className="chunk-empty">
          <Info size={24} />
          <strong>متن قطعه در دسترس نیست</strong>
          <p>
            این پاسخ پیش از ذخیره متن قطعه ایجاد شده است. برای مشاهده متن، پاسخ
            را دوباره تولید کنید.
          </p>
        </div>
      )}
      {!source.content && source.excerpt_truncated && (
        <p className="chunk-notice">
          فقط بخشی از این قطعه در پاسخ قبلی ذخیره شده است.
        </p>
      )}
      {source.context_truncated && (
        <p className="chunk-notice">
          به دلیل محدودیت طول، بخشی از این قطعه به مدل ارسال شده است.
        </p>
      )}
      <details className="chunk-technical">
        <summary>
          جزئیات فنی <ChevronDown size={14} />
        </summary>
        <dl className="chunk-information">
          {source.score_kind && (
            <>
              <dt>نوع امتیاز</dt>
              <dd dir="auto">{source.score_kind}</dd>
            </>
          )}
          {source.chunk_id && (
            <>
              <dt>شناسه قطعه</dt>
              <dd dir="auto">{source.chunk_id}</dd>
            </>
          )}
          {source.source_document_id && (
            <>
              <dt>شناسه سند اصلی</dt>
              <dd dir="auto">{source.source_document_id}</dd>
            </>
          )}
        </dl>
      </details>
    </Popup>
  );
}
