import type { ReactNode } from "react";

type StatusBannerProps = {
  tone?: "info" | "warning" | "error";
  children: ReactNode;
};

export default function StatusBanner({ tone = "info", children }: StatusBannerProps) {
  const classes = [
    "status",
    tone === "error" ? "error" : "",
    tone === "warning" ? "warning" : "",
  ]
    .filter(Boolean)
    .join(" ");
  return <div className={classes}>{children}</div>;
}
