using System;
using System.Collections.Generic;
using System.Text.Json;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.ProcessPower.DataLinks;
using Autodesk.ProcessPower.PnIDObjects;
using AcadApp = Autodesk.AutoCAD.ApplicationServices.Application;

namespace PlantMcpDispatch
{
    /// <summary>
    /// Operaciones que faltaban para dibujar una hoja entera desde cero:
    /// valvulas de control (cuerpo + actuador), grupos de linea (line numbers)
    /// y lineas asignadas a un grupo en el momento de crearlas.
    ///
    /// Anadido 08/10/2026 para la central de utilidades (hojas de area 9 y 10).
    /// </summary>
    internal static class UtilOps
    {
        // ------------------------------------------------------------ helpers
        private static string? GetString(JsonElement prms, string name)
        {
            if (prms.ValueKind != JsonValueKind.Object) return null;
            if (!prms.TryGetProperty(name, out JsonElement e)) return null;
            return e.ValueKind == JsonValueKind.String ? e.GetString() : null;
        }

        private static JsonElement RequireArray(JsonElement prms, string name)
        {
            if (prms.ValueKind != JsonValueKind.Object
                || !prms.TryGetProperty(name, out JsonElement e)
                || e.ValueKind != JsonValueKind.Array)
                throw new ArgumentException($"Falta '{name}' (array).");
            return e;
        }

        private static Document ActiveDoc()
        {
            return AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");
        }

        // ------------------------------------------------------- add_cvalve
        /// <summary>
        /// Coloca valvulas de control. En Plant 3D una valvula de control es
        /// cuerpo + actuador, por eso no vale AssetAdder.Add normal.
        /// params: { body, actuator, items: [ { at: [x,y], rotation? } ] }
        /// </summary>
        public static object AddControlValve(JsonElement prms)
        {
            string body = GetString(prms, "body")
                ?? throw new ArgumentException("Falta 'body' (estilo del cuerpo).");
            string actuator = GetString(prms, "actuator")
                ?? throw new ArgumentException("Falta 'actuator' (estilo del actuador).");
            JsonElement items = RequireArray(prms, "items");

            Document doc = ActiveDoc();
            var added = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            {
                foreach (JsonElement it in items.EnumerateArray())
                {
                    double x = 0, y = 0, rot = 0;
                    try
                    {
                        JsonElement at = it.GetProperty("at");
                        x = at[0].GetDouble();
                        y = at[1].GetDouble();
                        if (it.TryGetProperty("rotation", out JsonElement r) && r.ValueKind == JsonValueKind.Number)
                            rot = r.GetDouble();
                    }
                    catch (Exception ex)
                    {
                        failures.Add("item con 'at' invalido: " + ex.Message);
                        continue;
                    }

                    try
                    {
                        using (var adder = new AssetAdder(doc.Database, true))
                        {
                            int rowid = adder.AddControlValve(new Point3d(x, y, 0), body, actuator, rot);
                            added.Add(new Dictionary<string, object?>
                            {
                                ["rowid"] = rowid,
                                ["at"] = new[] { x, y },
                                ["rotation"] = rot,
                            });
                        }
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"({x},{y}): {ex.Message}");
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = added.Count + failures.Count,
                ["added"] = added,
                ["failures"] = failures,
            };
        }

        // -------------------------------------------------------- new_group
        /// <summary>
        /// Crea grupos de linea (line numbers) vacios y devuelve sus rowids,
        /// para pasarlos despues a add_line_g.
        /// params: { class: "PipeLineGroup" | "SignalLineGroup", count: 1 }
        /// </summary>
        public static object NewLineGroup(JsonElement prms)
        {
            string cls = GetString(prms, "class") ?? "PipeLineGroup";
            int count = 1;
            if (prms.ValueKind == JsonValueKind.Object
                && prms.TryGetProperty("count", out JsonElement c)
                && c.ValueKind == JsonValueKind.Number)
                count = Math.Max(1, c.GetInt32());

            DataLinksManager dlm = Plant3dAccess.GetPnidDataLinksManager(out string? note)
                ?? throw new InvalidOperationException(
                    "No hay DataLinksManager de la parte P&ID. " + (note ?? ""));

            var ids = new List<int>();
            var failures = new List<string>();
            var mgr = new LineGroupManager(dlm);

            for (int i = 0; i < count; i++)
            {
                try { ids.Add(mgr.Create(cls)); }
                catch (Exception ex) { failures.Add($"#{i}: {ex.Message}"); }
            }

            return new Dictionary<string, object?>
            {
                ["class"] = cls,
                ["group_ids"] = ids,
                ["failures"] = failures,
            };
        }

        // ------------------------------------------------------ add_line_g
        /// <summary>
        /// Igual que add_line pero asignando cada linea a un grupo existente.
        /// Sin grupo una linea no puede recibir numero de linea.
        /// params: { style, group?, items: [ { vertices: [[x,y],...], group? } ] }
        /// </summary>
        public static object AddLineInGroup(JsonElement prms)
        {
            string style = GetString(prms, "style")
                ?? throw new ArgumentException("Falta 'style' (estilo de linea).");
            JsonElement items = RequireArray(prms, "items");

            int groupDefault = -1;
            if (prms.ValueKind == JsonValueKind.Object
                && prms.TryGetProperty("group", out JsonElement g)
                && g.ValueKind == JsonValueKind.Number)
                groupDefault = g.GetInt32();

            Document doc = ActiveDoc();
            var added = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            {
                foreach (JsonElement it in items.EnumerateArray())
                {
                    var pts = new Point3dCollection();
                    try
                    {
                        foreach (JsonElement v in it.GetProperty("vertices").EnumerateArray())
                            pts.Add(new Point3d(v[0].GetDouble(), v[1].GetDouble(), 0));
                    }
                    catch (Exception ex)
                    {
                        failures.Add("item con 'vertices' invalido: " + ex.Message);
                        continue;
                    }
                    if (pts.Count < 2) { failures.Add("hacen falta al menos 2 vertices."); continue; }

                    int grp = groupDefault;
                    if (it.TryGetProperty("group", out JsonElement ig) && ig.ValueKind == JsonValueKind.Number)
                        grp = ig.GetInt32();

                    try
                    {
                        using (var adder = new LineSegmentAdder(doc.Database, true))
                        {
                            adder.CreateConnections = true;
                            adder.CreateNozzle = false;
                            adder.MergeLines = false;
                            adder.MergeGroups = false;
                            int rowid = grp > 0 ? adder.Add(pts, style, grp) : adder.Add(pts, style);
                            added.Add(new Dictionary<string, object?>
                            {
                                ["rowid"] = rowid,
                                ["group"] = grp > 0 ? grp : (object?)null,
                            });
                        }
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"linea: {ex.Message}");
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = added.Count + failures.Count,
                ["added"] = added,
                ["failures"] = failures,
            };
        }


        // -------------------------------------------------------- add_asset
        /// <summary>
        /// Como add_offpage, pero aceptando ESCALA. Imprescindible para los
        /// vasos: "Vessel Style" mide 2.25 x 7.50 (vertical, insertado por la
        /// base), asi que un calderin horizontal es rotation 90 + scale ~0.35.
        /// params: { style, items: [ { at: [x,y], rotation?, scale?: [sx,sy,sz] | s } ] }
        /// </summary>
        public static object AddAsset(JsonElement prms)
        {
            string style = GetString(prms, "style")
                ?? throw new ArgumentException("Falta 'style'.");
            JsonElement items = RequireArray(prms, "items");

            Document doc = ActiveDoc();
            var added = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            {
                foreach (JsonElement it in items.EnumerateArray())
                {
                    double x = 0, y = 0, rot = 0;
                    double sx = 1, sy = 1, sz = 1;
                    try
                    {
                        JsonElement at = it.GetProperty("at");
                        x = at[0].GetDouble();
                        y = at[1].GetDouble();
                        if (it.TryGetProperty("rotation", out JsonElement r) && r.ValueKind == JsonValueKind.Number)
                            rot = r.GetDouble();
                        if (it.TryGetProperty("scale", out JsonElement sc))
                        {
                            if (sc.ValueKind == JsonValueKind.Number)
                                sx = sy = sz = sc.GetDouble();
                            else if (sc.ValueKind == JsonValueKind.Array)
                            {
                                sx = sc[0].GetDouble();
                                sy = sc.GetArrayLength() > 1 ? sc[1].GetDouble() : sx;
                                sz = sc.GetArrayLength() > 2 ? sc[2].GetDouble() : 1.0;
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        failures.Add("item invalido: " + ex.Message);
                        continue;
                    }

                    try
                    {
                        using (var adder = new AssetAdder(doc.Database, true))
                        {
                            int rowid = adder.Add(new Point3d(x, y, 0), rot, style, new Scale3d(sx, sy, sz));
                            added.Add(new Dictionary<string, object?>
                            {
                                ["rowid"] = rowid,
                                ["at"] = new[] { x, y },
                                ["rotation"] = rot,
                                ["scale"] = new[] { sx, sy, sz },
                            });
                        }
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"({x},{y}): {ex.Message}");
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = added.Count + failures.Count,
                ["added"] = added,
                ["failures"] = failures,
            };
        }

        // ------------------------------------------------------------ erase
        /// <summary>
        /// Borra objetos por rowid. Necesario para rehacer un trazado sin
        /// dejar basura en el dibujo ni filas huerfanas en el .dcf.
        /// params: { rowids: [ 123, ... ] }
        /// </summary>
        public static object Erase(JsonElement prms)
        {
            var rowids = new List<int>();
            foreach (JsonElement e in RequireArray(prms, "rowids").EnumerateArray())
                if (e.ValueKind == JsonValueKind.Number) rowids.Add(e.GetInt32());

            Document doc = ActiveDoc();
            List<ObjectId> ids = Plant3dAccess.Locate(rowids, doc.Database,
                                                      out List<int> found, out List<int> notFound);

            int erased = 0;
            var failures = new List<string>();
            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                for (int i = 0; i < ids.Count; i++)
                {
                    try
                    {
                        var ent = (Entity)tr.GetObject(ids[i], OpenMode.ForWrite);
                        ent.Erase();
                        erased++;
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"rowid {(i < found.Count ? found[i] : -1)}: {ex.Message}");
                    }
                }
                tr.Commit();
            }

            return new Dictionary<string, object?>
            {
                ["erased"] = erased,
                ["not_found"] = notFound,
                ["failures"] = failures,
            };
        }


        // ---------------------------------------------------- assign_groups
        /// <summary>
        /// Cria grupos de linha e atribui segmentos ja existentes a eles, gravando
        /// numero e servico. E o que falta para numerar tubulacao ja desenhada:
        /// LineSegmentAdder so agrupa no momento de criar a linha.
        /// params: { groups: [ { lines:[rowid,...], number:"267", service:"P",
        ///                       class:"PipeLineGroup" } ] }
        /// </summary>
        public static object AssignGroups(JsonElement prms)
        {
            JsonElement grupos = RequireArray(prms, "groups");

            DataLinksManager dlm = Plant3dAccess.GetPnidDataLinksManager(out string? note)
                ?? throw new InvalidOperationException(
                    "No hay DataLinksManager de la parte P&ID. " + (note ?? ""));

            Document doc = ActiveDoc();
            var mgr = new LineGroupManager(dlm);
            var feitos = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            {
                foreach (JsonElement g in grupos.EnumerateArray())
                {
                    string cls = "PipeLineGroup";
                    if (g.TryGetProperty("class", out JsonElement ce) && ce.ValueKind == JsonValueKind.String)
                        cls = ce.GetString() ?? cls;

                    var ids = new List<int>();
                    if (g.TryGetProperty("lines", out JsonElement le) && le.ValueKind == JsonValueKind.Array)
                        foreach (JsonElement x in le.EnumerateArray())
                            if (x.ValueKind == JsonValueKind.Number) ids.Add(x.GetInt32());
                    if (ids.Count == 0) { failures.Add("grupo sem 'lines'."); continue; }

                    int gid;
                    try { gid = mgr.Create(cls); }
                    catch (Exception ex) { failures.Add("Create: " + ex.Message); continue; }

                    // "set" reatribui a linha (tira de grupo anterior); "add" so acrescenta
                    bool usarSet = true;
                    if (g.TryGetProperty("mode", out JsonElement me) && me.ValueKind == JsonValueKind.String)
                        usarSet = !string.Equals(me.GetString(), "add", StringComparison.OrdinalIgnoreCase);

                    int ok = 0;
                    foreach (int lid in ids)
                    {
                        try
                        {
                            if (usarSet) mgr.Set(gid, lid); else mgr.Add(gid, lid);
                            ok++;
                        }
                        catch (Exception ex)
                        {
                            try { mgr.Add(gid, lid); ok++; }
                            catch (Exception ex2)
                            { failures.Add($"grupo {gid} <- linha {lid}: {ex.Message} / {ex2.Message}"); }
                        }
                    }

                    // numero e servico
                    var names = new System.Collections.Specialized.StringCollection();
                    var vals = new System.Collections.Specialized.StringCollection();
                    if (g.TryGetProperty("number", out JsonElement ne) && ne.ValueKind == JsonValueKind.String)
                    { names.Add("LineNumber"); vals.Add(ne.GetString() ?? ""); }
                    if (g.TryGetProperty("service", out JsonElement se) && se.ValueKind == JsonValueKind.String)
                    { names.Add("Service"); vals.Add(se.GetString() ?? ""); }
                    if (names.Count > 0)
                    {
                        try { dlm.SetProperties(gid, names, vals); }
                        catch (Exception ex) { failures.Add($"props grupo {gid}: {ex.Message}"); }
                    }

                    feitos.Add(new Dictionary<string, object?>
                    {
                        ["group"] = gid, ["atribuidos"] = ok, ["pedidos"] = ids.Count,
                    });
                }
            }

            return new Dictionary<string, object?>
            {
                ["groups"] = feitos,
                ["failures"] = failures,
            };
        }


        // ----------------------------------------------------- remove_drawing
        /// <summary>
        /// Remove um desenho do projeto (a entrada, nao o arquivo em disco).
        /// Necessario quando um DWG foi substituido e o registro antigo fica
        /// orfao segurando tags no PnPTagRegistry.
        /// params: { guids: ["{....}"] }
        /// </summary>
        public static object RemoveDrawing(JsonElement prms)
        {
            JsonElement gs = RequireArray(prms, "guids");
            var prj = Autodesk.ProcessPower.PlantInstance.PlantApplication.CurrentProject
                ?? throw new InvalidOperationException("Nenhum projeto Plant 3D aberto.");
            var pnid = prj.ProjectParts["PnId"]
                ?? throw new InvalidOperationException("Projeto sem a parte 'PnId'.");

            var ok = new List<string>();
            var failures = new List<string>();
            foreach (JsonElement e in gs.EnumerateArray())
            {
                string? g = e.ValueKind == JsonValueKind.String ? e.GetString() : null;
                if (string.IsNullOrWhiteSpace(g)) { failures.Add("guid vazio"); continue; }
                try
                {
                    bool r = pnid.RemovePnPDrawingFile(g);
                    if (r) ok.Add(g); else failures.Add(g + ": RemovePnPDrawingFile devolveu false");
                }
                catch (Exception ex) { failures.Add(g + ": " + ex.Message); }
            }
            return new Dictionary<string, object?> { ["removed"] = ok, ["failures"] = failures };
        }


        // -------------------------------------------------------- own_asset
        /// <summary>
        /// Faz um ativo ser "dono" de outros (Asset.AddOwnedAsset). E como o
        /// Plant 3D modela agitador e motor montados num vaso: sem isso a
        /// Validation acusa "Unconnected components".
        /// params: { owner: rowid, owned: [rowid, ...] }
        /// </summary>
        public static object OwnAsset(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("owner", out JsonElement oe)
                || oe.ValueKind != JsonValueKind.Number)
                throw new ArgumentException("Falta 'owner' (rowid).");
            int owner = oe.GetInt32();
            var owned = new List<int>();
            foreach (JsonElement x in RequireArray(prms, "owned").EnumerateArray())
                if (x.ValueKind == JsonValueKind.Number) owned.Add(x.GetInt32());

            Document doc = ActiveDoc();
            List<ObjectId> ids = Plant3dAccess.Locate(
                new List<int> { owner }, doc.Database, out List<int> f1, out List<int> nf1);
            if (ids.Count == 0) throw new InvalidOperationException("owner nao encontrado no desenho.");
            List<ObjectId> alvos = Plant3dAccess.Locate(owned, doc.Database,
                                                        out List<int> f2, out List<int> nf2);

            int ok = 0;
            var failures = new List<string>();
            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                var dono = tr.GetObject(ids[0], OpenMode.ForWrite) as Asset;
                if (dono == null) throw new InvalidOperationException("owner nao e um Asset.");
                for (int i = 0; i < alvos.Count; i++)
                {
                    try { dono.AddOwnedAsset(alvos[i]); ok++; }
                    catch (Exception ex)
                    { failures.Add((i < f2.Count ? f2[i].ToString() : "?") + ": " + ex.Message); }
                }
                tr.Commit();
            }
            return new Dictionary<string, object?>
            {
                ["owner"] = owner, ["owned_ok"] = ok,
                ["not_found"] = nf2, ["failures"] = failures,
            };
        }

        // --------------------------------------------------------- save_doc
        /// <summary>
        /// Guarda el dibujo activo. Imprescindible: escribir propiedades NO
        /// ensucia el DWG, asi que sin un Save explicito la escritura se pierde.
        /// params: {}
        /// </summary>
        public static object SaveDoc(JsonElement prms)
        {
            Document doc = ActiveDoc();
            string name = doc.Name;
            using (DocumentLock _ = doc.LockDocument())
            {
                doc.Database.SaveAs(name, true, DwgVersion.Current, doc.Database.SecurityParameters);
            }
            return new Dictionary<string, object?> { ["saved"] = name };
        }

        // --------------------------------------------------------- open_doc
        /// <summary>
        /// Abre (o activa, si ya esta abierto) un DWG del proyecto.
        /// params: { path: "C:\\...\\hoja.dwg" }
        /// </summary>
        public static object OpenDoc(JsonElement prms)
        {
            string path = GetString(prms, "path")
                ?? throw new ArgumentException("Falta 'path'.");

            DocumentCollection dm = AcadApp.DocumentManager;
            foreach (Document d in dm)
            {
                if (string.Equals(d.Name, path, StringComparison.OrdinalIgnoreCase))
                {
                    dm.MdiActiveDocument = d;
                    return new Dictionary<string, object?> { ["opened"] = d.Name, ["was_open"] = true };
                }
            }

            Document nd = dm.Open(path, false);
            dm.MdiActiveDocument = nd;
            return new Dictionary<string, object?> { ["opened"] = nd.Name, ["was_open"] = false };
        }
    }
}
