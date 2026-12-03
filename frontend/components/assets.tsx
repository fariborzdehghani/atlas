"use client";
import { useState, useEffect } from "react";
import { ChevronRight, ChevronLeft, Table2 } from "lucide-react";
import { api, faNumber } from "./api";
import { PageHead, ErrorBox, Skeleton } from "./ui";
export function TableViewer() {
  const [ref, setRef] = useState(""),
    [data, setData] = useState<any>(null),
    [offset, setOffset] = useState(0),
    [error, setError] = useState(""),
    [value, setValue] = useState<any>(null);
  useEffect(() => {
    setRef(new URLSearchParams(location.search).get("ref") || "");
  }, []);
  useEffect(() => {
    if (!ref) return;
    setError("");
    api(
      "/assets/" +
        encodeURIComponent(ref) +
        "/table?offset=" +
        offset +
        "&limit=50",
    )
      .then(setData)
      .catch((e) => setError(e.message));
  }, [ref, offset]);
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title={data?.title || "جدول منبع"}
          back="/knowledge/"
          description="روی هر سلول کلیک کنید تا مقدار دقیق آن را همراه با زمینه ردیف ببینید."
        />
        <ErrorBox message={error} />
        {data ? (
          <>
            <div className="document-meta">
              <span>
                <Table2 size={15} /> {faNumber(data.total_rows)} ردیف
              </span>
              <span>{data.source?.source_pdf}</span>
            </div>
            {value && (
              <div className="exact-value" role="status">
                <span>{value.header}</span>
                <strong dir="auto">{value.value}</strong>
                <small>
                  ردیف {faNumber(value.row_index + 1)} · مقدار عیناً مطابق داده
                  منبع است.
                </small>
              </div>
            )}
            <div className="panel table-panel" style={{ marginTop: 20 }}>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>ردیف</th>
                      {data.headers.map((h: string, i: number) => (
                        <th key={i} dir="auto">
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.rows.map((row: string[], i: number) => (
                      <tr key={offset + i}>
                        <td>{faNumber(offset + i + 1)}</td>
                        {row.map((cell, j) => (
                          <td key={j}>
                            <button
                              className="cell-button"
                              dir="auto"
                              onClick={async () => {
                                try {
                                  setValue(
                                    await api(
                                      "/assets/" +
                                        encodeURIComponent(ref) +
                                        "/value",
                                      {
                                        method: "POST",
                                        body: JSON.stringify({
                                          column: String(j),
                                          row_index: offset + i,
                                        }),
                                      },
                                    ),
                                  );
                                } catch (e: any) {
                                  setError(e.message);
                                }
                              }}
                            >
                              {cell || "—"}
                            </button>
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="form-footer">
              <button
                className="button secondary"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - 50))}
              >
                <ChevronRight size={17} />
                قبلی
              </button>
              <span>
                ردیف {faNumber(offset + 1)} تا{" "}
                {faNumber(Math.min(offset + 50, data.total_rows))}
              </span>
              <button
                className="button secondary"
                disabled={!data.next_offset}
                onClick={() => setOffset(data.next_offset)}
              >
                بعدی
                <ChevronLeft size={17} />
              </button>
            </div>
            {data.quality_flags?.length > 0 && (
              <div className="info-box">
                یادداشت کیفیت: {data.quality_flags.join("، ")}
              </div>
            )}
          </>
        ) : (
          !error && <Skeleton variant="list" />
        )}
      </div>
    </div>
  );
}
