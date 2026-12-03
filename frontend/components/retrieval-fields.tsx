"use client";

export const retrievalDefaults = {
  chunk_size: 800,
  chunk_overlap: 80,
  min_chunk_size: 50,
  top_k: 12,
  candidate_k: 48,
  context_chars: 40000,
  hybrid: true,
  rerank: false,
};
export function RetrievalFields({
  value,
  onChange,
}: {
  value: typeof retrievalDefaults;
  onChange: (v: typeof retrievalDefaults) => void;
}) {
  const fields = [
    ["chunk_size", "اندازه بخش", 50, 8000, "تعداد واژه‌ها در هر بخش متنی"],
    [
      "chunk_overlap",
      "هم‌پوشانی بخش‌ها",
      0,
      Math.min(2000, value.chunk_size - 1),
      "واژه‌های مشترک میان دو بخش متوالی",
    ],
    [
      "min_chunk_size",
      "حداقل اندازه بخش",
      1,
      value.chunk_size,
      "بخش کوتاه انتهایی با بخش قبلی ادغام می‌شود؛ سند کوتاه حفظ می‌شود.",
    ],
    [
      "top_k",
      "تعداد منابع نهایی (Top K)",
      1,
      50,
      "حداکثر بخش‌های همه پایگاه‌های دانش در هر پاسخ",
    ],
    [
      "candidate_k",
      "تعداد نامزدهای بازیابی",
      value.top_k,
      200,
      "تعداد نامزدها پیش از انتخاب منابع نهایی",
    ],
    [
      "context_chars",
      "بودجه متن منابع",
      1000,
      200000,
      "حداکثر تعداد نویسه‌های منابع همه پایگاه‌ها در هر پرسش",
    ],
  ] as const;
  return (
    <fieldset className="retrieval-fields">
      <legend>بخش‌بندی و بازیابی</legend>
      <p className="muted">
        این تنظیمات برای همه پایگاه‌های دانش اعمال می‌شوند. واحد بخش‌بندی «واژه»
        است. تغییر بخش‌بندی برای اسناد موجود پس از پردازش دوباره اعمال می‌شود.
        تنظیمات بازیابی بلافاصله اعمال می‌شوند.
      </p>
      <div className="field-grid">
        {fields.map(([key, label, min, max, hint]) => (
          <label key={key}>
            {label}
            <input
              type="number"
              dir="ltr"
              aria-label={label}
              aria-describedby={"retrieval-" + key}
              required
              min={min}
              max={max}
              value={value[key]}
              onChange={(e) =>
                onChange({ ...value, [key]: Number(e.target.value) })
              }
            />
            <small id={"retrieval-" + key}>{hint}</small>
          </label>
        ))}
      </div>
      <label className="check-row">
        <input
          type="checkbox"
          checked={value.hybrid}
          onChange={(e) => onChange({ ...value, hybrid: e.target.checked })}
        />
        بازیابی ترکیبی واژگانی و برداری
      </label>
      <label className="check-row">
        <input
          type="checkbox"
          checked={value.rerank}
          onChange={(e) => onChange({ ...value, rerank: e.target.checked })}
        />
        بازرتبه‌بندی منابع
      </label>
      <small className="muted">
        برای بازیابی برداری و بازرتبه‌بندی، سرویس مربوط باید در «اتصال مدل‌ها و مسیریابی»
        تنظیم شود. در نبود سرویس، بازیابی واژگانی ادامه پیدا می‌کند.
      </small>
    </fieldset>
  );
}
