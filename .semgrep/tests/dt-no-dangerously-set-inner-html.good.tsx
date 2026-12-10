// Negative cases for dt-no-dangerously-set-inner-html: text is rendered as text.
export function Reason({ text }: { text: string }) {
  // ok: dt-no-dangerously-set-inner-html
  return <div className="reason">{text}</div>;
}

export function Snippet({ code }: { code: string }) {
  // ok: dt-no-dangerously-set-inner-html
  return (
    <pre>
      <code>{code}</code>
    </pre>
  );
}
