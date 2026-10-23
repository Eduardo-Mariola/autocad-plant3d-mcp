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
    /// Conectores de pagina (off-page connectors): leer el estilo de los que ya
    /// existen, colocar nuevos en el dibujo abierto y emparejar los de hojas
    /// distintas. Es lo que convierte ocho dibujos sueltos en una planta.
    /// </summary>
    internal static class OpcOps
    {
        /// <summary>
        /// asset_info: para cada rowid resuelto en el DWG abierto devuelve clase,
        /// nombre de estilo, posicion y puntos de conexion.
        /// params: { rowids: [ 123, ... ] }
        /// </summary>
        public static object AssetInfo(JsonElement prms)
        {
            List<int> rowids = ReadInts(prms, "rowids");
            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

            List<ObjectId> ids = Plant3dAccess.Locate(rowids, doc.Database,
                                                      out List<int> found, out List<int> notFound);

            var info = new List<object>();
            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                for (int i = 0; i < ids.Count; i++)
                {
                    var row = new Dictionary<string, object?>
                    {
                        ["rowid"] = i < found.Count ? found[i] : (object?)null,
                    };
                    try
                    {
                        DBObject o = tr.GetObject(ids[i], OpenMode.ForRead);
                        row["dxf"] = o.GetType().Name;
                        if (o is Asset a)
                        {
                            row["class_name"] = Safe(() => a.ClassName);
                            row["tag"] = Safe(() => a.TagValue);
                            row["style"] = Safe(() => PnIDStyleUtils.GetStyleNameFromId(a.StyleId));
                            row["position"] = Safe(() => new[] { a.Position.X, a.Position.Y, a.Position.Z });
                            row["rotation"] = Safe(() => (object)a.XAxisAngle);
                            var pts = new List<double[]>();
                            try
                            {
                                foreach (Point3d p in a.AttachmentPoints) pts.Add(new[] { p.X, p.Y, p.Z });
                            }
                            catch { }
                            row["attachment_points"] = pts;
                        }
                        else if (o is LineSegment ls)
                        {
                            row["class_name"] = Safe(() => ls.ClassName);
                            row["layer"] = Safe(() => ls.Layer);
                            var vs = new List<double[]>();
                            try
                            {
                                foreach (Point3d p in ls.Vertices) vs.Add(new[] { p.X, p.Y });
                            }
                            catch { }
                            row["vertices"] = vs;
                        }
                        else if (o is Entity e)
                        {
                            row["layer"] = Safe(() => e.Layer);
                            try
                            {
                                Extents3d ext = e.GeometricExtents;
                                row["min"] = new[] { ext.MinPoint.X, ext.MinPoint.Y };
                                row["max"] = new[] { ext.MaxPoint.X, ext.MaxPoint.Y };
                            }
                            catch { }
                        }
                    }
                    catch (Exception ex)
                    {
                        row["error"] = ex.Message;
                    }
                    info.Add(row);
                }
                tr.Commit();
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = rowids.Count,
                ["found"] = found,
                ["not_found"] = notFound,
                ["info"] = info,
            };
        }

        /// <summary>
        /// dwg_assets: inventario del DWG abierto en una sola llamada —
        /// cada objeto P&ID con su rowid, clase, tag y geometria. Evita ir y
        /// volver por cada fila cuando hay que planear donde colocar algo.
        /// params: { classes?: ["Primary", ...] }  (filtro opcional por clase)
        /// </summary>
        public static object DwgAssets(JsonElement prms)
        {
            var filtro = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (prms.ValueKind == JsonValueKind.Object && prms.TryGetProperty("classes", out JsonElement cs)
                && cs.ValueKind == JsonValueKind.Array)
            {
                foreach (JsonElement e in cs.EnumerateArray())
                    if (e.ValueKind == JsonValueKind.String) filtro.Add(e.GetString()!);
            }

            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

            var assets = new List<object>();
            var lines = new List<object>();

            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                var bt = (BlockTable)tr.GetObject(doc.Database.BlockTableId, OpenMode.ForRead);
                var ms = (BlockTableRecord)tr.GetObject(bt[BlockTableRecord.ModelSpace], OpenMode.ForRead);

                foreach (ObjectId id in ms)
                {
                    DBObject o;
                    try { o = tr.GetObject(id, OpenMode.ForRead); }
                    catch { continue; }

                    if (o is Asset a)
                    {
                        string cls = Safe(() => a.ClassName) as string ?? "";
                        if (filtro.Count > 0 && !filtro.Contains(cls)) continue;
                        var row = new Dictionary<string, object?>
                        {
                            ["rowid"] = Safe(() => (object)a.CacheId),
                            ["class_name"] = cls,
                            ["tag"] = Safe(() => a.TagValue),
                            ["style"] = Safe(() => PnIDStyleUtils.GetStyleNameFromId(a.StyleId)),
                            ["handle"] = id.Handle.ToString(),
                            ["position"] = Safe(() => new[] { a.Position.X, a.Position.Y }),
                            ["rotation"] = Safe(() => (object)a.XAxisAngle),
                        };
                        AddExtents(row, a);
                        assets.Add(row);
                    }
                    else if (o is LineSegment ls)
                    {
                        string cls = Safe(() => ls.ClassName) as string ?? "";
                        if (filtro.Count > 0 && !filtro.Contains(cls)) continue;
                        var vs = new List<double[]>();
                        try { foreach (Point3d p in ls.Vertices) vs.Add(new[] { p.X, p.Y }); }
                        catch { }
                        var row = new Dictionary<string, object?>
                        {
                            ["rowid"] = Safe(() => (object)ls.CacheId),
                            ["class_name"] = cls,
                            ["style"] = Safe(() => PnIDStyleUtils.GetStyleNameFromId(ls.StyleID)),
                            ["handle"] = id.Handle.ToString(),
                            ["vertices"] = vs,
                        };
                        AddExtents(row, ls);
                        lines.Add(row);
                    }
                    else if (o is Entity ent)
                    {
                        // tudo o mais (bloco de texto, moldura) tambem ocupa espaco
                        if (filtro.Count > 0) continue;
                        var row = new Dictionary<string, object?>
                        {
                            ["rowid"] = null,
                            ["class_name"] = "(" + ent.GetType().Name + ")",
                            ["layer"] = Safe(() => ent.Layer),
                            ["handle"] = id.Handle.ToString(),
                        };
                        AddExtents(row, ent);
                        if (ent is BlockReference br) AddBlockText(row, tr, br);
                        assets.Add(row);
                    }
                }
                tr.Commit();
            }

            return new Dictionary<string, object?>
            {
                ["drawing"] = System.IO.Path.GetFileName(doc.Name),
                ["assets"] = assets,
                ["lines"] = lines,
            };
        }

        /// <summary>
        /// add_offpage: coloca conectores de pagina en el DWG abierto.
        /// params: { style: "...", items: [ { at: [x, y], rotation?: rad } ] }
        /// Con las automatizaciones activas, colocarlo sobre el extremo libre de
        /// una linea crea la relacion linea-conector por si solo.
        /// </summary>
        public static object AddOffPage(JsonElement prms)
        {
            string style = GetString(prms, "style")
                ?? throw new ArgumentException("Falta 'style' (nombre del estilo del conector).");
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items' (array de { at: [x,y], rotation? }).");

            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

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
                        // enableAutomations: true -> deja que Plant 3D cree la
                        // conexion con la linea que pase por ese punto.
                        using (var adder = new AssetAdder(doc.Database, true))
                        {
                            int rowid = adder.Add(new Point3d(x, y, 0), rot, style);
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
                ["requested"] = items.GetArrayLength(),
                ["added"] = added,
                ["failures"] = failures,
            };
        }

        /// <summary>
        /// opc_connect: empareja conectores de pagina de hojas distintas.
        /// params: { pairs: [ [rowidA, rowidB], ... ] }
        /// </summary>
        public static object OpcConnect(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("pairs", out JsonElement pairs)
                || pairs.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'pairs' (array de [rowidA, rowidB]).");

            DataLinksManager dlm = Plant3dAccess.GetPnidDataLinksManager(out string? note)
                ?? throw new InvalidOperationException("No hay DataLinksManager de la parte P&ID. " + (note ?? ""));

            var mgr = new OffpageConnectionManager(dlm);
            var done = new List<object>();
            var failures = new List<string>();

            foreach (JsonElement p in pairs.EnumerateArray())
            {
                int a = 0, b = 0;
                try { a = p[0].GetInt32(); b = p[1].GetInt32(); }
                catch (Exception ex) { failures.Add("par invalido: " + ex.Message); continue; }

                try
                {
                    mgr.Connect(a, b);
                    done.Add(new Dictionary<string, object?>
                    {
                        ["a"] = a,
                        ["b"] = b,
                        ["a_connected_to"] = Safe(() => (object)mgr.GetConnectedRowId(a)),
                    });
                }
                catch (Exception ex)
                {
                    failures.Add($"{a}<->{b}: {ex.Message}");
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = pairs.GetArrayLength(),
                ["connected"] = done,
                ["failures"] = failures,
                ["note"] = note,
            };
        }

        /// <summary>
        /// opc_status: dice, para cada conector, si ya esta emparejado y con quien.
        /// params: { rowids: [ ... ] }
        /// </summary>
        public static object OpcStatus(JsonElement prms)
        {
            List<int> rowids = ReadInts(prms, "rowids");
            DataLinksManager dlm = Plant3dAccess.GetPnidDataLinksManager(out string? note)
                ?? throw new InvalidOperationException("No hay DataLinksManager de la parte P&ID. " + (note ?? ""));
            var mgr = new OffpageConnectionManager(dlm);

            var status = new List<object>();
            foreach (int r in rowids)
            {
                var row = new Dictionary<string, object?> { ["rowid"] = r };
                try
                {
                    row["connected"] = mgr.IsConnected(r);
                    row["to"] = mgr.GetConnectedRowId(r);
                }
                catch (Exception ex) { row["error"] = ex.Message; }
                status.Add(row);
            }
            return new Dictionary<string, object?> { ["status"] = status, ["note"] = note };
        }

        /// <summary>
        /// add_line: desenha linhas de P&ID (processo ou sinal) no DWG abierto.
        /// params: { style: "...", nozzle?: bool, connections?: bool, merge?: bool,
        ///            items: [ { vertices: [[x,y], ...] } ] }
        /// Con las automatizaciones activas, los extremos que caen sobre un
        /// activo se conectan solos.
        /// </summary>
        public static object AddLine(JsonElement prms)
        {
            string style = GetString(prms, "style")
                ?? throw new ArgumentException("Falta 'style' (nombre del estilo de linea).");
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items' (array de { vertices: [[x,y], ...] }).");

            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

            bool optConn = !(prms.TryGetProperty("connections", out JsonElement ce)
                             && ce.ValueKind == JsonValueKind.False);
            bool optNozzle = prms.TryGetProperty("nozzle", out JsonElement nz)
                             && nz.ValueKind == JsonValueKind.True;
            bool optMerge = prms.TryGetProperty("merge", out JsonElement mg)
                            && mg.ValueKind == JsonValueKind.True;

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

                    try
                    {
                        using (var adder = new LineSegmentAdder(doc.Database, true))
                        {
                            // As folhas de utilidades vieram sem bocal nenhum no
                            // equipamento, e sem bocal a ponta da linha nao tem
                            // onde se prender. Com nozzle=true o adder cria o
                            // bocal no ponto em que a linha encosta no equipamento.
                            adder.CreateConnections = optConn;
                            adder.CreateNozzle = optNozzle;
                            adder.MergeLines = optMerge;
                            adder.MergeGroups = false;
                            int rowid = adder.Add(pts, style);
                            added.Add(new Dictionary<string, object?>
                            {
                                ["rowid"] = rowid,
                                ["vertices"] = VertList(pts),
                            });
                        }
                    }
                    catch (Exception ex)
                    {
                        failures.Add(string.Join(" ", VertTxt(pts)) + ": " + ex.Message);
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = items.GetArrayLength(),
                ["added"] = added,
                ["failures"] = failures,
            };
        }

        /// <summary>
        /// move_entity: desloca entidades do DWG abierto por um delta.
        /// params: { items: [ { handle: "2DE0", dx: 0.0, dy: 0.0 } ] }
        /// Translacao pura: nao gira nem escala, so empurra.
        /// </summary>
        public static object MoveEntity(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items' (array de { handle, dx, dy }).");

            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

            var moved = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                foreach (JsonElement it in items.EnumerateArray())
                {
                    string? h = it.TryGetProperty("handle", out JsonElement he) && he.ValueKind == JsonValueKind.String
                        ? he.GetString() : null;
                    double dx = it.TryGetProperty("dx", out JsonElement e1) ? e1.GetDouble() : 0.0;
                    double dy = it.TryGetProperty("dy", out JsonElement e2) ? e2.GetDouble() : 0.0;
                    if (string.IsNullOrWhiteSpace(h)) { failures.Add("item sem 'handle'."); continue; }

                    try
                    {
                        var hd = new Handle(Convert.ToInt64(h, 16));
                        ObjectId id = doc.Database.GetObjectId(false, hd, 0);
                        var ent = (Entity)tr.GetObject(id, OpenMode.ForWrite);
                        ent.TransformBy(Matrix3d.Displacement(new Vector3d(dx, dy, 0)));
                        moved.Add(new Dictionary<string, object?>
                        {
                            ["handle"] = h,
                            ["type"] = ent.GetType().Name,
                            ["dx"] = dx,
                            ["dy"] = dy,
                        });
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"{h}: {ex.Message}");
                    }
                }
                tr.Commit();
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = items.GetArrayLength(),
                ["moved"] = moved,
                ["failures"] = failures,
            };
        }

        /// <summary>
        /// set_vertices: reescribe los vertices de una linea de P&ID ya existente,
        /// manteniendo su fila, su tag y su grupo.
        /// params: { items: [ { handle: "...", vertices: [[x,y], ...] } ] }
        /// </summary>
        public static object SetVertices(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items' (array de { handle, vertices }).");

            Document doc = AcadApp.DocumentManager.MdiActiveDocument
                ?? throw new InvalidOperationException("No hay dibujo abierto.");

            var done = new List<object>();
            var failures = new List<string>();

            using (DocumentLock _ = doc.LockDocument())
            using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
            {
                foreach (JsonElement it in items.EnumerateArray())
                {
                    string? h = it.TryGetProperty("handle", out JsonElement he) && he.ValueKind == JsonValueKind.String
                        ? he.GetString() : null;
                    if (string.IsNullOrWhiteSpace(h)) { failures.Add("item sem 'handle'."); continue; }

                    try
                    {
                        var pts = new List<Point3d>();
                        foreach (JsonElement v in it.GetProperty("vertices").EnumerateArray())
                            pts.Add(new Point3d(v[0].GetDouble(), v[1].GetDouble(), 0));

                        var hd = new Handle(Convert.ToInt64(h, 16));
                        ObjectId id = doc.Database.GetObjectId(false, hd, 0);
                        var ls = tr.GetObject(id, OpenMode.ForWrite) as LineSegment;
                        if (ls == null) { failures.Add($"{h}: nao e LineSegment."); continue; }

                        int atuais = ls.Vertices.Count;
                        if (pts.Count != atuais)
                        {
                            failures.Add($"{h}: tem {atuais} vertices, vieram {pts.Count} (nao mexo no numero).");
                            continue;
                        }
                        for (int i = 0; i < pts.Count; i++) ls.SetPointAt(i, pts[i]);
                        done.Add(new Dictionary<string, object?> { ["handle"] = h, ["vertices"] = pts.Count });
                    }
                    catch (Exception ex)
                    {
                        failures.Add($"{h}: {ex.Message}");
                    }
                }
                tr.Commit();
            }

            return new Dictionary<string, object?>
            {
                ["requested"] = items.GetArrayLength(),
                ["done"] = done,
                ["failures"] = failures,
            };
        }

        // ------------------------------------------------------------- helpers
        private static void AddExtents(Dictionary<string, object?> row, Entity e)
        {
            try
            {
                Extents3d ext = e.GeometricExtents;
                row["min"] = new[] { ext.MinPoint.X, ext.MinPoint.Y };
                row["max"] = new[] { ext.MaxPoint.X, ext.MaxPoint.Y };
            }
            catch { }
        }

        // Block name and one box per visible attribute text. A label block's own extents
        // reach back to its insertion point on the symbol, and a valve label's tag (above)
        // and size (below) together straddle the valve: only each text tells where ink is.
        private static void AddBlockText(Dictionary<string, object?> row, Transaction tr, BlockReference br)
        {
            try
            {
                ObjectId def = br.IsDynamicBlock ? br.DynamicBlockTableRecord : br.BlockTableRecord;
                row["block"] = ((BlockTableRecord)tr.GetObject(def, OpenMode.ForRead)).Name;
            }
            catch { }
            var texts = new List<double[]>();
            try
            {
                foreach (ObjectId aid in br.AttributeCollection)
                {
                    if (tr.GetObject(aid, OpenMode.ForRead) is not AttributeReference ar) continue;
                    if (ar.Invisible || string.IsNullOrWhiteSpace(ar.TextString)) continue;
                    Extents3d e = ar.GeometricExtents;
                    texts.Add(new[] { e.MinPoint.X, e.MinPoint.Y, e.MaxPoint.X, e.MaxPoint.Y });
                }
            }
            catch { }
            if (texts.Count > 0) row["texts"] = texts;
        }

        private static List<double[]> VertList(Point3dCollection pts)
        {
            var o = new List<double[]>();
            foreach (Point3d p in pts) o.Add(new[] { p.X, p.Y });
            return o;
        }

        private static List<string> VertTxt(Point3dCollection pts)
        {
            var o = new List<string>();
            foreach (Point3d p in pts) o.Add($"({p.X:0.###},{p.Y:0.###})");
            return o;
        }

        private static List<int> ReadInts(JsonElement prms, string name)
        {
            var list = new List<int>();
            if (prms.ValueKind != JsonValueKind.Object || !prms.TryGetProperty(name, out JsonElement arr)
                || arr.ValueKind != JsonValueKind.Array)
                throw new ArgumentException($"Falta '{name}' (array de enteros).");
            foreach (JsonElement e in arr.EnumerateArray()) list.Add(e.GetInt32());
            return list;
        }

        private static string? GetString(JsonElement prms, string name)
        {
            if (prms.ValueKind != JsonValueKind.Object) return null;
            if (!prms.TryGetProperty(name, out JsonElement e)) return null;
            return e.ValueKind == JsonValueKind.String ? e.GetString() : null;
        }

        private static object? Safe(Func<object?> f)
        {
            try { return f(); } catch { return null; }
        }
    }
}
