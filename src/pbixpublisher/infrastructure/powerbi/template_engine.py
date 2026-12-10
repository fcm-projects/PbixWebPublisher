"""Motor mínimo de plantillas para reproducir solicitudes capturadas del portal.

- renderTemplate: reemplaza {variable} en cadenas, diccionarios y listas.
  Si la cadena completa es un único marcador, conserva el tipo original del valor
  (útil cuando el portal espera un ID numérico y no un texto).
- extractPath: navega una respuesta JSON con rutas como "a.b.0.c" y admite filtros
  del tipo "items[objectId={reportId}].id".
"""
from __future__ import annotations

import re

_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_FILTER_SEGMENT = re.compile(r"^(\w*)\[(\w+)=(.+)\]$")


class TemplateError(KeyError):
    pass


def renderTemplate(value: object, variables: dict[str, object]) -> object:
    if isinstance(value, str):
        fullMatch = _PLACEHOLDER.fullmatch(value)
        if fullMatch:
            return _lookup(fullMatch.group(1), variables)
        return _PLACEHOLDER.sub(lambda match: str(_lookup(match.group(1), variables)), value)
    if isinstance(value, dict):
        return {key: renderTemplate(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [renderTemplate(item, variables) for item in value]
    return value


def extractPath(document: object, path: str, variables: dict[str, object] | None = None) -> object:
    resolvedPath = str(renderTemplate(path, variables or {}))
    current = document
    for segment in resolvedPath.split("."):
        filterMatch = _FILTER_SEGMENT.match(segment)
        if filterMatch:
            key, field, expected = filterMatch.groups()
            if key:
                current = _child(current, key, resolvedPath)
            if not isinstance(current, list):
                raise TemplateError(f"'{segment}' requiere una lista en la ruta '{resolvedPath}'.")
            current = next(
                (item for item in current
                 if isinstance(item, dict) and str(item.get(field, "")).casefold() == expected.casefold()),
                None,
            )
            if current is None:
                raise TemplateError(f"Ningún elemento cumple '{segment}' en la ruta '{resolvedPath}'.")
        else:
            current = _child(current, segment, resolvedPath)
    return current


def _child(current: object, segment: str, fullPath: str) -> object:
    try:
        if isinstance(current, list):
            return current[int(segment)]
        if isinstance(current, dict):
            return current[segment]
    except (KeyError, IndexError, ValueError) as error:
        raise TemplateError(f"No existe '{segment}' en la ruta '{fullPath}'.") from error
    raise TemplateError(f"No se puede navegar '{segment}' en la ruta '{fullPath}'.")


def _lookup(name: str, variables: dict[str, object]) -> object:
    if name not in variables:
        raise TemplateError(f"Variable de plantilla no definida: '{name}'.")
    return variables[name]
