"""Jerarquía de errores del publicador."""


class PublisherError(Exception):
    """Error base del publicador."""


class PolicyViolationError(PublisherError):
    """El paquete no cumple las reglas de publicación."""


class AuthenticationError(PublisherError):
    """No fue posible obtener un token válido."""


class ExternalServiceError(PublisherError):
    """Un servicio externo respondió con error."""


class ImportFailedError(PublisherError):
    """La importación del .pbix en Power BI no terminó correctamente."""


class EmbedCodeError(PublisherError):
    """No fue posible generar el enlace público."""


class ConfigurationError(PublisherError):
    """La configuración no coincide con los recursos existentes (sitio, biblioteca, lista, columnas)."""


class InvalidRequestError(PublisherError):
    """La solicitud está incompleta o es inconsistente."""


class SourceNotFoundError(PublisherError):
    """El archivo indicado no existe en SharePoint."""


ERROR_CODES: tuple[tuple[type[Exception], str], ...] = (
    (InvalidRequestError, "InvalidRequest"),
    (SourceNotFoundError, "SourceNotFound"),
    (PolicyViolationError, "PolicyViolation"),
    (ConfigurationError, "Configuration"),
    (AuthenticationError, "ServiceNotAuthenticated"),
    (ImportFailedError, "ImportFailed"),
    (EmbedCodeError, "EmbedCode"),
    (ExternalServiceError, "ExternalService"),
)


def errorCodeFor(error: Exception) -> str:
    """Código estable del error, igual en la respuesta HTTP y en el resultado del trabajo."""
    for errorType, code in ERROR_CODES:
        if isinstance(error, errorType):
            return code
    return "Unexpected"
