import { ApiError } from "../api/client";

const MESSAGES: Record<string, string> = {
  queue_full: "La cola está llena. Inténtalo de nuevo en unos segundos.",
  payload_too_large: "El fichero supera el límite configurado.",
  invalid_content_length: "La petición tiene un tamaño no válido.",
  invalid_audio: "El fichero no es un audio válido o no se puede decodificar.",
  engine_unavailable: "El motor no está disponible. Revisa el estado del servicio.",
  resident_unavailable: "El modo residente está desactivado en el servidor.",
  settings_write_failed: "El servidor no pudo guardar los ajustes. Comprueba los permisos y el espacio disponible.",
  engine_timeout: "El motor superó el tiempo máximo de inferencia.",
  engine_error: "El motor devolvió un error.",
  engine_cancelled: "La inferencia se canceló.",
  request_timeout: "La petición sigue en curso; consulta el trabajo en la lista.",
  job_not_completed: "El trabajo aún no ha terminado.",
  job_active: "El trabajo sigue activo; espera a que termine.",
  job_terminal: "El trabajo ya está en un estado final.",
  job_not_found: "El trabajo no existe o se ha eliminado.",
  result_expired: "La transcripción ha caducado por la política de retención.",
  audio_expired: "El audio ya no está disponible por la política de retención.",
  unsupported_parameter: "El motor no admite ese parámetro.",
  unsupported_language: "El idioma no está disponible en ese motor.",
  unsupported_model: "El modelo no está disponible en ese motor.",
  unsupported_timestamp_granularity: "El motor no ofrece timestamps de palabra.",
  unsupported_transcript_mode: "El modo de transcripción no está disponible.",
  unsupported_response_format: "El formato de respuesta no está disponible.",
  unknown_segment: "El segmento ya no existe.",
  duplicate_segment: "Hay segmentos duplicados en la edición.",
  unknown_scopes: "La clave contiene permisos desconocidos.",
  key_not_found: "La clave no existe.",
  unauthorized: "La clave API no es válida o ha caducado.",
  invalid_api_key: "La clave API no es válida o ha caducado.",
  network_error: "No se pudo contactar con el backend.",
  aborted: "La operación se canceló.",
  request_failed: "La petición falló.",
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return MESSAGES[error.code] ?? error.message;
  }
  if (error instanceof Error) return error.message;
  return "Se produjo un error inesperado.";
}

export function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
