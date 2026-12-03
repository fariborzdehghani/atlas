import Link from "next/link";
import { ChevronDown, Table2 } from "lucide-react";
import { faNumber } from "./api";

type TableSource = {
  source_pdf?: string;
  source_document?: string;
  source_page?: number;
};

type TableAsset = {
  reference?: string;
  table_id?: string;
  source?: TableSource;
};

type TablePreview = TableAsset & {
  kind: "table";
  title?: string;
  headers?: string[];
  rows?: string[][];
  total_rows?: number;
  next_offset?: number | null;
};

type TableValue = TableAsset & {
  kind: "value";
  header?: string;
  row_index?: number;
  value: string;
};

export type AnswerTableAsset = TablePreview | TableValue;

export type AnswerTable = {
  key: string;
  reference?: string;
  previews: TablePreview[];
  values: TableValue[];
};

export function groupAnswerTables(assets: AnswerTableAsset[]) {
  const groups = new Map<string, AnswerTable>();
  assets.forEach((asset, index) => {
    const reference = asset.reference || asset.table_id;
    const key = reference ? `table:${reference}` : `asset:${index}`;
    const group = groups.get(key) ?? {
      key,
      reference,
      previews: [],
      values: [],
    };
    if (asset.kind === "table") group.previews.push(asset);
    else group.values.push(asset);
    groups.set(key, group);
  });
  return [...groups.values()];
}

export function tableTitle(table: AnswerTable) {
  return table.previews.find((preview) => preview.title)?.title || "جدول منبع";
}

function Preview({ table }: { table: TablePreview }) {
  const rows = table.rows ?? [];
  if (!rows.length) return null;

  const end = table.next_offset ?? table.total_rows;
  const start = end === undefined ? undefined : end - rows.length + 1;
  let rowLabel = `${faNumber(rows.length)} ردیف`;
  if (start !== undefined && end !== undefined && start > 0) {
    rowLabel =
      start === end
        ? `ردیف ${faNumber(start)}`
        : `ردیف‌های ${faNumber(start)} تا ${faNumber(end)}`;
  }
  return (
    <details className="answer-table-preview">
      <summary>
        <span>پیش‌نمایش جدول</span>
        <span className="answer-evidence-meta">{rowLabel}</span>
        <ChevronDown
          size={15}
          className="answer-evidence-chevron"
          aria-hidden="true"
        />
      </summary>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {table.headers?.map((header, index) => (
                <th key={index} dir="auto" scope="col">
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                {row.map((cell, column) => (
                  <td key={column} dir="auto">
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function AnswerEvidence({ tables }: { tables: AnswerTable[] }) {
  if (!tables.length) return null;

  return (
    <details className="answer-evidence">
      <summary>
        <Table2 size={17} aria-hidden="true" />
        <span>
          <strong>جدول‌ها و مقادیر منبع</strong>
          <small>برای بررسی پاسخ، داده‌های ثبت‌شده در منبع را ببینید.</small>
        </span>
        <ChevronDown
          size={16}
          className="answer-evidence-chevron"
          aria-hidden="true"
        />
      </summary>
      {tables.map((table) => (
        <section className="answer-evidence-table" key={table.key}>
          <h3>
            <bdi>{tableTitle(table)}</bdi>
          </h3>
          <TableEvidence table={table} />
        </section>
      ))}
    </details>
  );
}

export function TableEvidence({ table }: { table: AnswerTable }) {
  const { reference, previews, values } = table;
  const source = [...previews, ...values]
    .map((asset) => asset.source)
    .find((source) => source?.source_pdf || source?.source_page);
  return (
    <>
      {(source?.source_pdf || source?.source_page) && (
        <p className="answer-evidence-meta">
          {source.source_pdf && (
            <>
              سند <bdi>{source.source_pdf}</bdi>
            </>
          )}
          {source.source_pdf && source.source_page ? " · " : null}
          {source.source_page ? `صفحه ${faNumber(source.source_page)}` : null}
        </p>
      )}
      {values.length > 0 && (
        <dl className="answer-evidence-values">
          {values.map(({ header, row_index, value }, index) => (
            <div key={index}>
              <dt>
                {header ? (
                  <>
                    ستون <bdi>{header}</bdi>
                  </>
                ) : (
                  "سلول جدول"
                )}
                {typeof row_index === "number" && (
                  <small>ردیف {faNumber(row_index + 1)}</small>
                )}
              </dt>
              <dd>
                <bdi>{value === "" ? "سلول خالی" : value}</bdi>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {previews.map((table, index) => (
        <Preview key={index} table={table} />
      ))}
      {reference && (
        <Link
          className="text-link answer-evidence-link"
          href={"/assets/table/?ref=" + encodeURIComponent(reference)}
        >
          مشاهده جدول کامل
        </Link>
      )}
    </>
  );
}
