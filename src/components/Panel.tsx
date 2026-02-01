import type { HTMLAttributes } from "react";

type PanelProps = HTMLAttributes<HTMLDivElement>;

export default function Panel({ className, ...props }: PanelProps) {
  const classes = ["panel", className].filter(Boolean).join(" ");
  return <div className={classes} {...props} />;
}
