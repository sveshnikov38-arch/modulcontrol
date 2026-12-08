"use client";

/**
 * Тред комментариев (ТЗ PART 6 UX): обсуждение в карточке любой сущности.
 * API: GET /comments?entity_type={t}&entity_id={id} → {data: Comment[]};
 *      POST /comments {entity_type, entity_id, text} → {data: Comment};
 *      DELETE /comments/{id} — только свои (author_id === текущий user.id из /auth/me).
 *
 * R-06-060 вложения: у Comment нет поля attachments (контракт _payload в
 * comments.py: id/entity/author/text/mentions/created_at) и миграции запрещены,
 * поэтому вложение — документ реестра (POST /documents/upload, право
 * document.upload), на который в текст комментария добавляется markdown-ссылка
 * `[имя · размер](/api/mc/documents/{id}/download)`. GET метаданных attachments
 * не отдаёт — рендерим чипы честно из markdown-ссылок текста; клик по чипу —
 * подписанный URL (GET /documents/{id}/download), как в разделе Документы.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api, apiUpload, apiUrl, can, type Me } from "@/lib/mc-api";
import { fmtDateTime } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { AtSign, FileText, Loader2, MessageSquare, Paperclip, Send, Trash2, X } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

export interface McComment {
  id: string;
  entity_type: string;
  entity_id: string;
  author_id: string;
  author_name: string;
  text: string;
  mentions: string[];
  created_at: string;
  is_deleted: boolean;
}

// ---------------- R-06-060: вложения комментария (markdown-ссылки на реестр документов) ----------------

/** Ещё не отправленное вложение: файл уже в реестре (POST /documents/upload), ссылка уйдёт при отправке. */
interface PendingAttachment { id: string; name: string; size: number }

/** Вложение, распознанное в тексте существующего комментария. */
interface RenderedAttachment { docId: string; name: string; size: string | null }

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

/** Markdown-ссылка вложения; имя чистим от markdown-символов, размер — честный из File.size. */
function attachmentLink(a: PendingAttachment): string {
  const safe = a.name.replace(/[[\]()]/g, " ").replace(/\s+/g, " ").trim() || "вложение";
  return `[${safe} · ${fmtSize(a.size)}](/api/mc/documents/${a.id}/download)`;
}

const ATTACHMENT_RE = /\[([^\]\n]+)\]\((\/api\/mc\/documents\/[0-9a-fA-F-]{8,64}\/download)\)/g;
const SIZE_TAIL_RE = /^(.*)\s·\s(\d+(?:\.\d+)?\s(?:Б|КБ|МБ|ГБ))$/;

/** Извлечение вложений из markdown-ссылок текста (метаданных attachments в GET /comments нет).
 *  Возвращает чипы и текст без строк-ссылок (mentions в остатке не задеты). */
function extractAttachments(text: string): { chips: RenderedAttachment[]; rest: string } {
  const chips: RenderedAttachment[] = [];
  const rest = text.replace(ATTACHMENT_RE, (_m, label: string, url: string) => {
    const docId = (url.match(/documents\/([0-9a-fA-F-]+)\/download/) ?? [])[1] ?? "";
    const mSize = SIZE_TAIL_RE.exec(label);
    chips.push({ docId, name: (mSize ? mSize[1] : label).trim(), size: mSize ? mSize[2] : null });
    return "";
  });
  return { chips, rest };
}

/** Подсветка @упоминаний: разбиваем текст по токенам @name и оборачиваем их в бейдж. */
function CommentText({ text }: { text: string }) {
  const parts = text.split(/(@[A-Za-zА-Яа-яЁё0-9_.-]+)/g);
  return (
    <div className="whitespace-pre-wrap break-words text-sm text-zinc-700">
      {parts.map((p, i) =>
        p.startsWith("@") ? (
          <span key={i} className="rounded bg-sky-50 px-1 font-medium text-sky-700">{p}</span>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </div>
  );
}

/** Сотрудники для @-автокомплита (R-06-060): GET /users требует admin.users —
 *  без права список недоступен, dropdown не показывается (честная деградация). */
interface MentionUser { id: string; first_name?: string | null; last_name?: string | null; username?: string | null; email?: string | null }

function mentionLabel(u: MentionUser): string {
  const name = [u.first_name, u.last_name].filter(Boolean).join(" ").trim();
  return name || u.username || u.email?.split("@")[0] || u.id.slice(0, 8);
}

/** Извлекает упоминание, набираемое перед курсором: «@слово» → "слово" | null. */
function activeMention(text: string, caret: number): string | null {
  const before = text.slice(0, caret);
  const m = /(?:^|\s)@([A-Za-zА-Яа-яЁё0-9_.-]*)$/.exec(before);
  return m ? m[1] : null;
}

export function CommentThread({ entityType, entityId }: { entityType: string; entityId: string }) {
  const { toast } = useToast();
  const [comments, setComments] = useState<McComment[] | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // R-06-060: @-автокомплит упоминаний (если /users доступен — admin.users)
  const [mentionUsers, setMentionUsers] = useState<MentionUser[] | null>(null);
  const [caret, setCaret] = useState(0);
  // R-06-060: вложения — файлы уже в реестре, ссылки добавляются в текст при отправке
  const [pending, setPending] = useState<PendingAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const canAttach = !!me && can(me.permissions, "document.upload");

  useEffect(() => {
    api<MentionUser[]>("/users").then((r) => setMentionUsers(Array.isArray(r) ? r : []))
      .catch(() => setMentionUsers(null));
  }, []);

  const load = useCallback(() => {
    api<McComment[]>(
      `/comments?entity_type=${encodeURIComponent(entityType)}&entity_id=${encodeURIComponent(entityId)}`,
    )
      .then((d) => setComments(Array.isArray(d) ? d : []))
      .catch((e) => {
        setComments([]);
        toast({
          title: "Не удалось загрузить комментарии",
          description: e instanceof Error ? e.message : "Ошибка",
          variant: "destructive",
        });
      });
  }, [entityType, entityId, toast]);

  useEffect(() => {
    setComments(null);
    load();
  }, [load]);

  // /auth/me — один раз: определяем СВОИ комментарии (кнопка удаления)
  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => setMe(null));
  }, []);

  /** Выбор файла: multipart POST /documents/upload (право document.upload, документ
   *  привязывается к той же сущности, что и комментарий) → id/имя в pending. */
  async function onFilePicked(f: File) {
    if (uploading || sending) return;
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", f);
      fd.append("document_type", "OTHER");
      fd.append("entity_type", entityType);
      fd.append("entity_id", entityId);
      const created = await apiUpload<{ id: string; name?: string }>("/documents/upload", fd, { retries: 0 });
      setPending((prev) => [...prev, { id: created.id, name: created.name || f.name, size: f.size }]);
    } catch (e) {
      toast({
        title: "Вложение не загружено",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  /** Снятие ещё не отправленного вложения: best-effort DELETE /documents/{id}
   *  (без document.delete файл останется в реестре — источник Provenance). */
  async function dropPending(a: PendingAttachment) {
    setPending((prev) => prev.filter((x) => x.id !== a.id));
    try {
      await api(`/documents/${a.id}`, { method: "DELETE" });
    } catch {
      /* best-effort */
    }
  }

  /** Клик по чипу вложения: подписанный URL (GET /documents/{id}/download) —
   *  тот же честный поток, что в разделе Документы (доступ по document.read + ACL). */
  async function openAttachment(docId: string) {
    if (downloadingId) return;
    setDownloadingId(docId);
    try {
      const { url } = await api<{ url: string }>(`/documents/${docId}/download`);
      window.open(url.startsWith("/api/v1") ? apiUrl(url) : url, "_blank", "noopener");
    } catch (e) {
      toast({
        title: "Не удалось скачать вложение",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setDownloadingId(null);
    }
  }

  async function send() {
    const base = text.trim();
    if ((!base && pending.length === 0) || sending) return;
    // Лимит поля comments.text — 5000 символов (comments.py CommentCreateIn), ссылки считаются
    const links = pending.map(attachmentLink);
    const full = [base, ...links].filter(Boolean).join("\n");
    if (full.length > 5000) {
      toast({
        title: "Комментарий слишком длинный",
        description: "Лимит 5000 символов с учётом вложений — сократите текст",
        variant: "destructive",
      });
      return;
    }
    setSending(true);
    try {
      const created = await api<McComment>("/comments", {
        method: "POST",
        body: { entity_type: entityType, entity_id: entityId, text: full },
      });
      setText("");
      setPending([]);
      // Автообновление: добавляем ответ API и подтягиваем список (упорядочивание/mentions с бэка)
      setComments((prev) => {
        const rest = prev ?? [];
        return created?.id ? [...rest, created] : rest;
      });
      if (!created?.id) load();
      bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      toast({
        title: "Комментарий не отправлен",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setSending(false);
    }
  }

  /** Удаление доступно только для СВОИХ комментариев (author_id === текущий user.id). */
  async function remove(c: McComment) {
    if (deletingId) return;
    setDeletingId(c.id);
    try {
      await api(`/comments/${c.id}`, { method: "DELETE" });
      setComments((prev) => (prev ?? []).filter((x) => x.id !== c.id));
      toast({ title: "Комментарий удалён" });
    } catch (e) {
      toast({
        title: "Не удалось удалить",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setDeletingId(null);
    }
  }

  const myId = me?.user.id;
  const ordered = [...(comments ?? [])].sort(
    (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
  );

  // Автокомплит: активное упоминание перед курсором + фильтр по коллегам
  const mentionQuery = activeMention(text, caret);
  const mentionMatches = mentionUsers && mentionQuery !== null
    ? mentionUsers.filter((u) => mentionLabel(u).toLowerCase().includes(mentionQuery.toLowerCase())).slice(0, 6)
    : [];

  /** Вставка выбранного коллеги вместо набираемого «@…» (R-06-060). */
  const insertMention = useCallback((u: MentionUser) => {
    const ta = textareaRef.current;
    if (!ta) return;
    const pos = ta.selectionStart ?? text.length;
    const before = text.slice(0, pos).replace(/@([A-Za-zА-Яа-яЁё0-9_.-]*)$/, `@${mentionLabel(u)} `);
    const next = before + text.slice(pos);
    setText(next);
    requestAnimationFrame(() => {
      ta.focus();
      const np = before.length;
      ta.setSelectionRange(np, np);
      setCaret(np);
    });
  }, [text]);

  return (
    <div className="space-y-4">
      {comments === null ? (
        <div className="space-y-3">
          <Skeleton className="h-16" />
          <Skeleton className="h-16 w-3/4" />
        </div>
      ) : ordered.length === 0 ? (
        <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed p-8 text-center">
          <MessageSquare className="h-6 w-6 text-zinc-300" aria-hidden />
          <div className="text-sm font-medium text-zinc-600">Обсуждения ещё нет — начните первым</div>
          <div className="text-xs text-zinc-400">
            Комментарии видны всей команде; упоминайте коллег через @имя
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {ordered.map((c) => {
            const mine = myId != null && c.author_id === myId;
            return (
              <div key={c.id} className={cn("rounded-lg border p-3", c.is_deleted && "opacity-60")}>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-100 text-[11px] font-semibold text-zinc-600">
                      {(c.author_name || "?").slice(0, 1).toUpperCase()}
                    </span>
                    <span className="truncate text-sm font-medium">{c.author_name || "Пользователь"}</span>
                    <span className="shrink-0 text-xs text-zinc-400">{fmtDateTime(c.created_at)}</span>
                  </div>
                  {mine && !c.is_deleted && (
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7 shrink-0 text-red-500 hover:bg-red-50 hover:text-red-600"
                      disabled={deletingId === c.id}
                      onClick={() => remove(c)}
                      aria-label="Удалить комментарий"
                      title="Удалить свой комментарий"
                    >
                      {deletingId === c.id
                        ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        : <Trash2 className="h-3.5 w-3.5" />}
                    </Button>
                  )}
                </div>
                {c.is_deleted
                  ? <div className="text-sm italic text-zinc-400">Комментарий удалён</div>
                  : (() => {
                      // R-06-060: вложения рендерятся из markdown-ссылок текста (метаданных в GET нет);
                      // остаток текста идёт в CommentText — подсветка @упоминаний сохраняется.
                      const { chips, rest } = extractAttachments(c.text);
                      const clean = rest.replace(/\n{3,}/g, "\n\n").trim();
                      return (
                        <>
                          {clean && <CommentText text={clean} />}
                          {chips.length > 0 && (
                            <div className={cn("flex flex-wrap gap-1.5", clean && "mt-2")}>
                              {chips.map((a, i) => (
                                <button
                                  key={`${a.docId}-${i}`}
                                  type="button"
                                  className="flex max-w-[280px] min-h-9 cursor-pointer items-center gap-1.5 rounded-md border bg-zinc-50 px-2 py-1 text-left text-xs hover:bg-zinc-100 disabled:cursor-default disabled:opacity-70"
                                  disabled={downloadingId === a.docId}
                                  onClick={() => void openAttachment(a.docId)}
                                  title={a.name}
                                  aria-label={`Скачать вложение ${a.name}`}
                                >
                                  {downloadingId === a.docId
                                    ? <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-zinc-400" />
                                    : <FileText className="h-3.5 w-3.5 shrink-0 text-zinc-400" />}
                                  <span className="min-w-0 flex-1 truncate font-medium text-zinc-700">{a.name}</span>
                                  {a.size && <span className="shrink-0 text-zinc-400">{a.size}</span>}
                                </button>
                              ))}
                            </div>
                          )}
                        </>
                      );
                    })()}
              </div>
            );
          })}
          <div ref={bottomRef} />
        </div>
      )}

      {/* Форма ввода: Enter — перенос строки, Ctrl/Cmd+Enter — отправка; @ — dropdown коллег */}
      <div className="relative rounded-lg border p-3">
        <Textarea
          ref={textareaRef}
          value={text}
          onChange={(e) => { setText(e.target.value); setCaret(e.target.selectionStart ?? e.target.value.length); }}
          onKeyUp={(e) => setCaret((e.target as HTMLTextAreaElement).selectionStart ?? 0)}
          onClick={(e) => setCaret((e.target as HTMLTextAreaElement).selectionStart ?? 0)}
          onKeyDown={(e) => {
            if (mentionMatches.length > 0 && (e.key === "Enter" || e.key === "Tab") && mentionQuery !== null) {
              e.preventDefault();
              insertMention(mentionMatches[0]);
              return;
            }
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              void send();
            }
          }}
          placeholder="Напишите комментарий… @имя — упомянуть коллегу"
          rows={3}
          className="resize-none"
          aria-label="Текст комментария"
          aria-describedby="mention-hint"
        />
        {/* Ожидающие отправки вложения (уже в реестре; ссылки уйдут в текст) */}
        {pending.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {pending.map((a) => (
              <span key={a.id} className="flex max-w-[300px] items-center gap-1.5 rounded-md border bg-zinc-50 px-2 py-1 text-xs">
                <Paperclip className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                <span className="min-w-0 flex-1 truncate font-medium text-zinc-700" title={a.name}>{a.name}</span>
                <span className="shrink-0 text-zinc-400">{fmtSize(a.size)}</span>
                <button
                  type="button"
                  className="ml-0.5 rounded p-0.5 text-zinc-400 hover:bg-zinc-200 hover:text-zinc-600"
                  disabled={sending}
                  onClick={() => void dropPending(a)}
                  aria-label={`Убрать вложение ${a.name}`}
                  title="Убрать вложение">
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        )}
        {/* Dropdown упоминаний (R-06-060) */}
        {mentionMatches.length > 0 && mentionQuery !== null && (
          <div className="absolute inset-x-3 bottom-full z-10 mb-1 overflow-hidden rounded-lg border bg-white shadow-md"
               role="listbox" aria-label="Коллеги для упоминания">
            {mentionMatches.map((u, i) => (
              <button key={u.id} type="button" role="option" aria-selected={i === 0}
                      className={cn("flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left text-sm hover:bg-zinc-100", i === 0 && "bg-zinc-50")}
                      onMouseDown={(e) => { e.preventDefault(); insertMention(u); }}>
                <AtSign className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                <span className="min-w-0 flex-1 truncate">{mentionLabel(u)}</span>
                {u.username && <span className="shrink-0 text-xs text-zinc-400">@{u.username}</span>}
              </button>
            ))}
          </div>
        )}
        <div className="mt-2 flex items-center gap-1">
          {/* R-06-060: вложение — POST /documents/upload (право document.upload);
              кнопка ≥44px (a11y touch-таргет), без права честно скрыта */}
          {canAttach && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept=".pdf,.doc,.docx,.txt,.rtf,.jpg,.jpeg,.png,.xls,.xlsx,.csv"
                onChange={(e) => { const f = e.target.files?.[0]; if (f) void onFilePicked(f); }}
                aria-label="Файл вложения"
              />
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-11 w-11 shrink-0 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-700"
                disabled={uploading || sending}
                onClick={() => fileInputRef.current?.click()}
                aria-label="Прикрепить файл"
                title="Прикрепить файл (документ реестра)">
                {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Paperclip className="h-4 w-4" />}
              </Button>
            </>
          )}
          <span id="mention-hint" className="min-w-0 flex-1 text-xs text-zinc-400">
            Ctrl+Enter — отправить{mentionUsers === null ? " · @упоминания доступны администраторам" : ""}
          </span>
          <Button size="sm" onClick={() => void send()} disabled={sending || uploading || (!text.trim() && pending.length === 0)}>
            {sending ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Send className="mr-1.5 h-3.5 w-3.5" />}
            Отправить
          </Button>
        </div>
      </div>
    </div>
  );
}
