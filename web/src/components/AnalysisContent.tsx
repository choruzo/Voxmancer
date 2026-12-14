import { useEffect, useRef } from "react";
import type { AnalysisItem, Segment } from "../api/client";
import { formatTimestamp } from "../lib/format";

type Source = {
  segments?: Segment[];
  onSeek?: (segment: Segment) => void;
};

function Citations({ ids, source }: { ids: number[]; source: Source }) {
  return (
    <span className="analysis-citations">
      {[...new Set(ids)].map((id) => {
        const segment = source.segments?.find((s) => s.index === id);
        if (!segment || !source.onSeek) return <span key={id}>[{id}]</span>;
        const time = formatTimestamp(segment.start);
        return (
          <button type="button" className="analysis-cite mono" key={id}
            title={segment.text} aria-label={`Ir a la cita ${time}`}
            onClick={() => source.onSeek?.(segment)}>
            {time}
          </button>
        );
      })}
    </span>
  );
}

export function conversation(items: AnalysisItem[], last?: AnalysisItem) {
  const turns: AnalysisItem[] = [];
  const seen = new Set<string>();
  let current = last;
  while (current?.profile === "chat" && current.result?.question && !seen.has(current.id)) {
    seen.add(current.id);
    turns.unshift(current);
    const parent: string | null | undefined = current.result.previous_id;
    current = parent ? items.find((item) => item.id === parent) : undefined;
  }
  return turns;
}

export function ChatThread({ turns, source, pending }: {
  turns: AnalysisItem[];
  source: Source;
  pending?: string;
}) {
  const log = useRef<HTMLDivElement>(null);
  const last = turns.at(-1)?.id;
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [last, pending]);
  return (
    <div ref={log} className="analysis-chat" role="log" aria-label="Conversación" tabIndex={0}>
      {turns.map((turn) => {
        const result = turn.result?.result;
        return (
          <div className="chat-turn" key={turn.id}>
            <div className="chat-question">{turn.result?.question}</div>
            <div className="chat-answer stack-sm">
              <strong className="small">Voxmancer</strong>
              {result?.topics?.length ? result.topics.map((topic, index) => (
                <div key={index}>{topic.summary}
                  <Citations ids={topic.segment_ids} source={source} />
                </div>
              )) : result?.overview}
            </div>
          </div>
        );
      })}
      {pending && <div className="chat-question">{pending}</div>}
    </div>
  );
}

export function AnalysisContent({ item, source, saving, toggle }: {
  item: AnalysisItem;
  source: Source;
  saving: boolean;
  toggle: (index: number, done: boolean) => void;
}) {
  const result = item.result?.result;
  if (!result) return null;
  const completed = item.completed_tasks ?? [];
  const tasks = result.action_items ?? [];
  const decisions = result.decisions ?? [];
  const questions = result.open_questions ?? [];
  return (
    <div className="stack analysis-content">
      <div className="stack-sm">
        {result.title && <strong>{result.title}</strong>}
        {result.overview && <p className="no-margin">{result.overview}</p>}
      </div>
      <div className="analysis-cards">
        {decisions.length > 0 && (
          <section className="analysis-card">
            <h4>Decisiones <span>{decisions.length}</span></h4>
            {decisions.map((decision, index) => (
              <div key={index}>{decision.text}<Citations ids={decision.segment_ids} source={source} /></div>
            ))}
          </section>
        )}
        {tasks.length > 0 && (
          <section className="analysis-card">
            <h4>Tareas <span>{completed.length} de {tasks.length}</span></h4>
            {tasks.map((task, index) => (
              <div key={index}>
                <label className="analysis-task">
                  <input type="checkbox" checked={completed.includes(index)} disabled={saving || item.stale}
                    onChange={(e) => toggle(index, e.target.checked)} />
                  <span>{task.task}</span>
                </label>
                <div className="small muted">
                  {task.owner || "Sin responsable"} · {task.due_date || task.due_text || "Sin plazo"}
                  <Citations ids={task.segment_ids} source={source} />
                </div>
              </div>
            ))}
          </section>
        )}
        {questions.length > 0 && (
          <section className="analysis-card">
            <h4>Preguntas abiertas <span>{questions.length}</span></h4>
            {questions.map((question, index) => (
              <div key={index}>{question.text}<Citations ids={question.segment_ids} source={source} /></div>
            ))}
          </section>
        )}
      </div>
      {Boolean(result.topics?.length) && (
        <details open={item.profile === "study" || item.profile === "custom"}>
          <summary>Temas tratados ({result.topics?.length})</summary>
          {result.topics?.map((topic, index) => (
            <p key={index}><strong>{topic.title}</strong><br />{topic.summary}
              <Citations ids={topic.segment_ids} source={source} />
            </p>
          ))}
        </details>
      )}
    </div>
  );
}
