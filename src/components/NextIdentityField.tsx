import { useEffect, useId, useRef } from "react";
import { identityTooLong } from "./IdentityProfile";

const limit = 500;
const length = (text: string) => Array.from(text).length;

/** 身份档案文本框：随内容增高（有上限，再多才出现滚动条），超 500 字时红字提示并由调用方禁用保存。 */
export function NextIdentityField({ text, onChange, disabled, rows = 4, describedBy }: {
  text: string; onChange: (text: string) => void; disabled: boolean; rows?: number; describedBy?: string;
}) {
  const id = useId();
  const ref = useRef<HTMLTextAreaElement>(null);
  const tooLong = identityTooLong(text);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight + 2, 360)}px`;
  }, [text]);
  return <div className="next-settings-field">
    <p id={id} className="next-settings-hint">每次微信分析都会把这段文字发给模型，请只写简短具体的身份。</p>
    <textarea ref={ref} className="next-field-textarea next-settings-identity" aria-label="身份档案" rows={rows}
      aria-describedby={`${id} ${id}-count ${describedBy ?? ""}`.trim()} aria-invalid={tooLong}
      placeholder="例如：小林，示例实验室协调员。" value={text} disabled={disabled}
      onChange={event => onChange(event.target.value)} />
    <div id={`${id}-count`} className={`next-settings-count${tooLong ? " is-over" : ""}`}>
      {tooLong && <span role="alert" id={`${id}-over`}>请缩短至 {limit} 字以内</span>}
      <span className="next-settings-count-num">{length(text)} / {limit} 字</span>
    </div>
  </div>;
}
