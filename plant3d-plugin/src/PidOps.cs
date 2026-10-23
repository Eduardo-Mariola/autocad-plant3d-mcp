using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Text.Json;
using Autodesk.ProcessPower.DataLinks;
using Autodesk.ProcessPower.PlantInstance;
using Autodesk.ProcessPower.ProjectManager;

namespace PlantMcpDispatch
{
    /// <summary>
    /// Operaciones de autoria/consolidacion de P&ID anadidas sobre el dispatcher
    /// original: abrir un proyecto por ruta y escribir propiedades (tags) de
    /// filas ya existentes. Lo de solo lectura se hace en Python leyendo el .dcf.
    /// </summary>
    internal static class PidOps
    {
        /// <summary>
        /// open_project: carga el Project.xml indicado y lo deja como proyecto actual.
        /// params: { path: "...\Project.xml", full_load?: true }
        /// </summary>
        public static object OpenProject(JsonElement prms)
        {
            string path = GetString(prms, "path")
                ?? throw new ArgumentException("Falta el parametro 'path' (ruta al Project.xml).");

            bool fullLoad = true;
            if (prms.ValueKind == JsonValueKind.Object
                && prms.TryGetProperty("full_load", out JsonElement fl)
                && (fl.ValueKind == JsonValueKind.False || fl.ValueKind == JsonValueKind.True))
            {
                fullLoad = fl.GetBoolean();
            }

            if (!PlantProject.IsValidProjectFile(path))
                throw new InvalidOperationException($"No es un Project.xml valido de Plant 3D: '{path}'.");

            string? before = null;
            try { before = PlantApplication.CurrentProject?.ProjectFolderPath; } catch { }

            PlantProject prj = PlantProject.LoadProject(path, fullLoad, string.Empty, string.Empty)
                ?? throw new InvalidOperationException($"LoadProject devolvio null para '{path}'.");

            // bCloseCurrent: true -> cierra el proyecto que estuviera abierto.
            PlantApplication.SetCurrentProject(prj, true);

            var parts = new List<string>();
            try
            {
                ProjectPartCollection pc = prj.ProjectParts;
                foreach (string n in pc.Names) parts.Add(n);
            }
            catch (Exception ex) { parts.Add("(no se pudieron leer las partes: " + ex.Message + ")"); }

            return new Dictionary<string, object?>
            {
                ["ok"] = true,
                ["project_before"] = before,
                ["project_name"] = SafeName(prj),
                ["project_folder"] = SafeFolder(prj),
                ["parts"] = parts,
            };
        }

        /// <summary>project_info: datos del proyecto actualmente abierto.</summary>
        public static object ProjectInfo()
        {
            PlantProject? prj = null;
            try { prj = PlantApplication.CurrentProject; } catch { }
            if (prj == null)
                return new Dictionary<string, object?> { ["open"] = false };

            var parts = new List<string>();
            try { foreach (string n in prj.ProjectParts.Names) parts.Add(n); } catch { }

            return new Dictionary<string, object?>
            {
                ["open"] = true,
                ["project_name"] = SafeName(prj),
                ["project_folder"] = SafeFolder(prj),
                ["parts"] = parts,
            };
        }

        /// <summary>
        /// set_props: escribe propiedades sobre filas existentes del P&ID.
        /// params: { items: [ { rowid: 123, props: { "Tag": "T-102", ... } }, ... ] }
        /// Devuelve cuantas filas se escribieron y los fallos individuales.
        /// </summary>
        public static object SetProps(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items' (array de {rowid, props}).");

            DataLinksManager dlm = Plant3dAccess.GetPnidDataLinksManager(out string? note)
                ?? throw new InvalidOperationException(
                    "No hay DataLinksManager de la parte P&ID. " + (note ?? ""));

            int written = 0;
            var failures = new List<string>();

            foreach (JsonElement it in items.EnumerateArray())
            {
                int rowid;
                try { rowid = it.GetProperty("rowid").GetInt32(); }
                catch (Exception ex) { failures.Add("item sin rowid valido: " + ex.Message); continue; }

                if (!it.TryGetProperty("props", out JsonElement props) || props.ValueKind != JsonValueKind.Object)
                {
                    failures.Add($"rowid {rowid}: sin objeto 'props'.");
                    continue;
                }

                var names = new StringCollection();
                var values = new StringCollection();
                foreach (JsonProperty p in props.EnumerateObject())
                {
                    names.Add(p.Name);
                    values.Add(p.Value.ValueKind == JsonValueKind.String
                        ? (p.Value.GetString() ?? string.Empty)
                        : p.Value.ToString());
                }
                if (names.Count == 0) { failures.Add($"rowid {rowid}: 'props' vacio."); continue; }

                try
                {
                    dlm.SetProperties(rowid, names, values);
                    written++;
                }
                catch (Exception ex)
                {
                    failures.Add($"rowid {rowid}: {ex.Message}");
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = items.GetArrayLength(),
                ["written"] = written,
                ["failures"] = failures,
                ["note"] = note,
            };
        }

        /// <summary>
        /// add_drawing: registra um DWG na parte P&ID do projeto atual.
        /// params: { files: ["...dwg", ...], titles?: {"...dwg": "titulo"} }
        /// </summary>
        public static object AddDrawing(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("files", out JsonElement files)
                || files.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'files' (array de rutas .dwg).");

            PlantProject prj = PlantApplication.CurrentProject
                ?? throw new InvalidOperationException("No hay proyecto Plant 3D abierto.");

            Project pnid = prj.ProjectParts["PnId"]
                ?? throw new InvalidOperationException("El proyecto no tiene parte 'PnId'.");

            var added = new List<object>();
            var failures = new List<string>();

            foreach (JsonElement fe in files.EnumerateArray())
            {
                string? file = fe.ValueKind == JsonValueKind.String ? fe.GetString() : null;
                if (string.IsNullOrWhiteSpace(file)) { failures.Add("entrada vacia en 'files'."); continue; }

                string title = System.IO.Path.GetFileNameWithoutExtension(file);
                if (prms.TryGetProperty("titles", out JsonElement titles)
                    && titles.ValueKind == JsonValueKind.Object
                    && titles.TryGetProperty(System.IO.Path.GetFileName(file), out JsonElement t)
                    && t.ValueKind == JsonValueKind.String)
                {
                    title = t.GetString() ?? title;
                }

                try
                {
                    bool exists = false, illegalXrefs = false;
                    string guid = pnid.AddPnPDrawingFile(file, string.Empty, title, ref exists, ref illegalXrefs);
                    added.Add(new Dictionary<string, object?>
                    {
                        ["file"] = file,
                        ["title"] = title,
                        ["guid"] = guid,
                        ["already_existed"] = exists,
                        ["illegal_xrefs"] = illegalXrefs,
                    });
                }
                catch (Exception ex)
                {
                    failures.Add($"{file}: {ex.Message}");
                }
            }

            try { prj.Save(); } catch (Exception ex) { failures.Add("Save(): " + ex.Message); }

            return new Dictionary<string, object?>
            {
                ["requested"] = files.GetArrayLength(),
                ["added"] = added,
                ["failures"] = failures,
            };
        }

        // ------------------------------------------------------------- helpers
        private static string? GetString(JsonElement prms, string name)
        {
            if (prms.ValueKind != JsonValueKind.Object) return null;
            if (!prms.TryGetProperty(name, out JsonElement e)) return null;
            return e.ValueKind == JsonValueKind.String ? e.GetString() : null;
        }

        private static string? SafeName(PlantProject prj)
        {
            try { return prj.Name; } catch { return null; }
        }

        private static string? SafeFolder(PlantProject prj)
        {
            try { return prj.ProjectFolderPath; } catch { return null; }
        }
    }
}
