import { PageHeader, Card } from "../components/ui";

export function NewTranscriptionPage() {
  return (
    <>
      <PageHeader
        title="Nueva transcripción"
        subtitle="Sube un audio, elige motor y opciones y sigue el trabajo."
      />
      <Card title="Formulario" hint="Pendiente de implementar en M3.2.">
        <p className="muted">Esta vista se implementa en el hito M3.2.</p>
      </Card>
    </>
  );
}
