import type { ButtonHTMLAttributes } from "react";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary";
};

export default function Button({
  variant = "primary",
  className,
  ...props
}: ButtonProps) {
  const classes = ["button", variant === "secondary" ? "secondary" : "", className]
    .filter(Boolean)
    .join(" ");
  return <button className={classes} {...props} />;
}
