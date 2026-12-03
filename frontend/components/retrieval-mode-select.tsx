"use client";
import * as Select from "@radix-ui/react-select";
import { BookOpen, Check, ChevronDown, Compass } from "lucide-react";

const modes = [
  {
    value: "legacy",
    label: "معمولی",
    description: "جست‌وجوی منابع و پاسخ مستقیم",
    icon: BookOpen,
  },
  {
    value: "agent",
    label: "دستیار جستجو",
    description: "بررسی مرحله‌به‌مرحلهٔ متن، تصویر و جدول",
    icon: Compass,
  },
] as const;

export function RetrievalModeSelect({
  value,
  onChange,
  disabled,
}: {
  value: "legacy" | "agent";
  onChange: (value: "legacy" | "agent") => void;
  disabled?: boolean;
}) {
  const Icon = modes.find((mode) => mode.value === value)!.icon;
  return (
    <Select.Root
      dir="rtl"
      value={value}
      onValueChange={(next) => onChange(next === "agent" ? "agent" : "legacy")}
      disabled={disabled}
    >
      <Select.Trigger
        className="retrieval-mode-trigger"
        data-mode={value}
        aria-label="حالت پاسخ‌گویی"
        title="انتخاب روش پاسخ‌گویی"
      >
        <Icon size={15} />
        <Select.Value />
        <Select.Icon>
          <ChevronDown size={13} />
        </Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Content
          className="retrieval-mode-menu"
          position="popper"
          side="top"
          align="start"
          sideOffset={10}
          collisionPadding={12}
        >
          <Select.Viewport>
            <div className="retrieval-mode-heading" aria-hidden="true">
              روش پاسخ‌گویی
            </div>
            {modes.map((mode) => (
              <Select.Item
                className="retrieval-mode-option"
                key={mode.value}
                value={mode.value}
                textValue={mode.label}
              >
                <span className="retrieval-mode-option-icon">
                  <mode.icon size={19} />
                </span>
                <span className="retrieval-mode-option-copy">
                  <Select.ItemText>{mode.label}</Select.ItemText>
                  <small>{mode.description}</small>
                </span>
                <Select.ItemIndicator className="retrieval-mode-check">
                  <Check size={16} />
                </Select.ItemIndicator>
              </Select.Item>
            ))}
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  );
}
