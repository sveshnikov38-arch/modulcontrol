import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { Toaster } from "@/components/ui/toaster";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "MODULCONTROL — операционный слой для технических продаж и проектных поставок",
  description:
    "От технического запроса до финансового результата под контролем: требования → КП и маржа → договор → проект → закупка → поставка → исполнение → закрытие. Ворота на критических решениях, Project Truth, неизменяемый аудит, бэкапы БД и документов.",
  keywords: [
    "MODULCONTROL",
    "технические продажи",
    "проектные поставки",
    "контроль проекта",
    "закупки",
    "поставки",
    "требования",
    "маржа",
    "Project Truth",
    "сквозной контроль",
  ],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="ru" suppressHydrationWarning>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased bg-background text-foreground`}
      >
        {/*
          Dev-only фильтр ошибок браузерных расширений (MetaMask и аналоги).
          Источник решения: worklog OPS-RECOVERY-20261021 — Runtime Error
          «Failed to connect to MetaMask» приходил из chrome-extension://…/scripts/inpage.js
          (расширение браузера пользователя, инжектируемое в каждую страницу),
          код приложения обращений к window.ethereum/web3 не имеет.
          Скрипт регистрируется первым потомком <body> (раньше рантайма Next.js),
          capture-фаза, stopImmediatePropagation ТОЛЬКО для error/unhandledrejection
          с filename/stack вида chrome|moz|safari|edge-extension://.
          process.env.NODE_ENV === "development" → в production-сборке скрипт
          отсутствует; ошибки самого приложения остаются видимыми.
        */}
        {process.env.NODE_ENV === "development" && (
          <script
            dangerouslySetInnerHTML={{
              __html: `(function(){if(typeof window==="undefined")return;var EXT=/(chrome|moz|safari|edge)-extension:\\/\\//i;function textOf(e){try{return[(e&&e.filename)||"",e&&e.error&&e.error.stack||"",e&&e.message||"",(e&&e.reason&&e.reason.stack)||""].join(" ")}catch(_){return""}}window.addEventListener("error",function(e){if(EXT.test(textOf(e))){e.stopImmediatePropagation()}},true);window.addEventListener("unhandledrejection",function(e){if(EXT.test(textOf(e))){e.stopImmediatePropagation()}})})();`,
            }}
          />
        )}
        {children}
        <Toaster />
      </body>
    </html>
  );
}
