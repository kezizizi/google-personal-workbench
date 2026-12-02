import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...values: ClassValue[]) {
  return twMerge(clsx(values));
}

export const uiText = (value: string) => value.replaceAll(" / ", " · ").replaceAll("（", " ").replaceAll("）", "");
