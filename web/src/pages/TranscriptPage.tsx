import { PageHeader, Card } from "../components/ui";

export function TranscriptPage() {
  return (
    <>
      <PageHeader title="Transcripción" subtitle="Texto, segmentos, audio y edición." />
      <Card title="Visor" hint="Pendiente de implementar en M3.4 y M3.5.">
        <p className="muted">Esta vista se implementa en los hitos M3.4 y M3.5.</p>
      </Card>
    </>
  );
}
