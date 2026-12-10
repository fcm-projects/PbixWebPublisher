/* Textos en español para los visores ReDoc y Swagger UI.
 * Ninguno de los dos trae traducciones: se reemplazan sus etiquetas fijas (botones, títulos, avisos) en cuanto
 * aparecen en pantalla. El contenido de la API (descripciones, nombres de campos, ejemplos) no se toca.
 * Si al actualizar un visor aparece una etiqueta nueva en inglés, se agrega aquí. */
(function () {
  "use strict";

  var redoc = {
    "Download OpenAPI specification": "Descargar la especificación OpenAPI",
    "Download OpenAPI specification:": "Descargar la especificación OpenAPI:",
    "Download": "Descargar",
    "Search...": "Buscar…",
    "No results found": "Sin resultados",
    "Responses": "Respuestas",
    "Response Schema:": "Esquema de la respuesta:",
    "Response Headers": "Encabezados de la respuesta",
    "Request Body schema:": "Esquema del cuerpo de la solicitud:",
    "Authorizations:": "Autorización:",
    "Request samples": "Ejemplos de solicitud",
    "Response samples": "Ejemplos de respuesta",
    "Payload": "Cuerpo",
    "Content type": "Tipo de contenido",
    "Copy": "Copiar",
    "Copied": "Copiado",
    "Expand all": "Expandir todo",
    "Collapse all": "Contraer todo",
    "required": "obligatorio",
    "Default:": "Valor predeterminado:",
    "Example:": "Ejemplo:",
    "Examples": "Ejemplos",
    "Example": "Ejemplo",
    "Enum:": "Valores posibles:",
    "Enum": "Valores posibles",
    "Value:": "Valor:",
    "Array of": "Lista de",
    "objects": "objetos",
    "Parameters": "Parámetros",
    "Successful Response": "Respuesta correcta",
    "Validation Error": "Error de validación",
    "Deprecated": "Obsoleto"
  };

  var swagger = {
    "Authorize": "Autorizar",
    "Available authorizations": "Autorizaciones disponibles",
    "Username:": "Usuario:",
    "Password:": "Contraseña:",
    "Authorized": "Autorizado",
    "Logout": "Cerrar sesión",
    "Close": "Cerrar",
    "Try it out": "Probar",
    "Cancel": "Cancelar",
    "Execute": "Ejecutar",
    "Clear": "Limpiar",
    "Parameters": "Parámetros",
    "No parameters": "Sin parámetros",
    "Name": "Nombre",
    "Description": "Descripción",
    "Type": "Tipo",
    "Request body": "Cuerpo de la solicitud",
    "required": "obligatorio",
    "Responses": "Respuestas",
    "Code": "Código",
    "Details": "Detalle",
    "Media type": "Tipo de contenido",
    "Controls Accept header.": "Define el encabezado Accept.",
    "Example Value": "Ejemplo",
    "Edit Value": "Editar valor",
    "Schema": "Esquema",
    "Schemas": "Esquemas",
    "Headers:": "Encabezados:",
    "Server response": "Respuesta del servidor",
    "Response body": "Cuerpo de la respuesta",
    "Response headers": "Encabezados de la respuesta",
    "Request URL": "URL de la solicitud",
    "Download": "Descargar",
    "Loading...": "Cargando…",
    "Undocumented": "No documentado",
    "Successful Response": "Respuesta correcta",
    "Validation Error": "Error de validación",
    "Available values": "Valores disponibles",
    "Default value": "Valor predeterminado",
    "Send empty value": "Enviar vacío",
    "Copy to clipboard": "Copiar",
    "Expand all": "Expandir todo",
    "Collapse all": "Contraer todo",
    "Controls": "Define el encabezado",
    "header.": "",
    "path": "ruta",
    "query": "consulta",
    "header": "encabezado",
    "(query)": "(consulta)",
    "(path)": "(ruta)",
    "(header)": "(encabezado)",
    "Please correct the following validation errors and try again.": "Corrige estos errores y vuelve a intentarlo.",
    "Required field is not provided": "Falta un campo obligatorio",
    "Failed to fetch.": "No se pudo conectar con el servicio."
  };

  /* ReDoc escribe «query Parameters» en dos textos seguidos; en español el orden se invierte. */
  var parameterPlaces = { query: "de consulta", path: "de ruta", header: "de encabezado", cookie: "de cookie" };
  var ATTRIBUTES = ["placeholder", "title", "aria-label"];

  function lookup(map, key) {
    return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : null;
  }

  function translate(root, map) {
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    var nodes = [], node;
    while ((node = walker.nextNode())) nodes.push(node);
    nodes.forEach(function (text, i) {
      var raw = text.nodeValue, key = raw.trim();
      if (!key) return;
      var next = nodes[i + 1];
      if (parameterPlaces[key] && next && next.nodeValue.trim() === "Parameters") {
        text.nodeValue = raw.replace(key, "Parámetros");
        next.nodeValue = next.nodeValue.replace("Parameters", parameterPlaces[key]);
        return;
      }
      var value = lookup(map, key);
      if (value !== null) { text.nodeValue = raw.replace(key, value); return; }
      /* Tipos combinados: «string or null», «JobResultModel (object) or null». */
      if (/\S or \S/.test(key) && /^[\w ()-]+$/.test(key)) text.nodeValue = raw.replace(/ or /g, " o ");
    });
    root.querySelectorAll("[placeholder], [title], [aria-label]").forEach(function (el) {
      ATTRIBUTES.forEach(function (name) {
        var current = el.getAttribute(name);
        var value = current && lookup(map, current.trim());
        if (value) el.setAttribute(name, value);
      });
    });
  }

  function watch(root, map) {
    if (!root) return;
    var options = { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES };
    var scheduled = false;
    var observer = new MutationObserver(function () {
      if (scheduled) return;
      scheduled = true;
      window.requestAnimationFrame(run);
    });
    function run() {
      scheduled = false;
      observer.disconnect();
      translate(root, map);
      observer.observe(root, options);
    }
    run();
  }

  window.PortalI18n = { watch: watch, redoc: redoc, swagger: swagger };
})();
