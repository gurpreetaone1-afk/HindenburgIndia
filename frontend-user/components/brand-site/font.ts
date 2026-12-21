import { Archivo } from "next/font/google";

/** Typeface of the own-site pages (CSS var --font-bs, see brand-site.css). */
export const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], display: "swap", variable: "--font-bs" });
