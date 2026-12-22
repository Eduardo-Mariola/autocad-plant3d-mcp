using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Runtime;
using Autodesk.ProcessPower.PnP3dStructureObjects;
using Autodesk.ProcessPower.PlantInstance;
using Autodesk.ProcessPower.ProjectManager;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Application;

[assembly: CommandClass(typeof(Bz3d.Cmds))]

namespace Bz3d
{
    /// <summary>
    /// Le C:\temp\bz3d_cmd.json = {"op": "...", "params": {...}} e escreve C:\temp\bz3d_res.json
    /// = {"ok": bool, "payload": ..., "error": "..."}. Comando = Versao.CMD (muda a cada build).
    /// </summary>
    public class Cmds
    {
        const string DIR = @"C:\temp";
        static readonly JsonSerializerOptions JO = new() { WriteIndented = false };

        [CommandMethod(Versao.CMD, CommandFlags.Modal)]
        public static void Run()
        {
            string cmdf = Path.Combine(DIR, "bz3d_cmd.json"), resf = Path.Combine(DIR, "bz3d_res.json");
            var res = new Dictionary<string, object>();
            try
            {
                using var jd = JsonDocument.Parse(File.ReadAllText(cmdf, Encoding.UTF8));
                string op = jd.RootElement.GetProperty("op").GetString();
                JsonElement p = jd.RootElement.TryGetProperty("params", out var pp) ? pp : default;
                res["payload"] = Dispatch(op, p);
                res["ok"] = true;
            }
            catch (System.Exception ex)
            {
                res["ok"] = false;
                res["error"] = ex.GetType().Name + ": " + ex.Message + " | " + (ex.StackTrace ?? "").Split('\n').FirstOrDefault();
            }
            string tmp = resf + ".tmp";
            File.WriteAllText(tmp, JsonSerializer.Serialize(res, JO), new UTF8Encoding(false));
            File.Move(tmp, resf, true);
            try { File.Delete(cmdf); } catch { }
        }

        static object Dispatch(string op, JsonElement p)
        {
            switch (op)
            {
                case "ping": return new { cmd = Versao.CMD, doc = AcApp.DocumentManager.MdiActiveDocument?.Name };
                case "add_drawing": return AddDrawing(p);
                case "catalog": return CatalogInfo(p);
                case "members": return Members(p);
                case "footings": return Footings(p);
                case "gratings": return Gratings(p);
                case "solids": return Solids(p);
                case "polylines": return Polylines(p);
                case "count": return Count(p);
                case "erase_layer": return EraseLayer(p);
                case "layers": return Layers(p);
                case "props": return Props(p);
                case "list": return ListEnts(p);
                case "eq_types": return EqOps.Types(p);
                case "eq_info": return EqOps.Info(p);
                case "eq_create": return EqOps.Create(p);
                case "noz_catalog": return EqOps.NozCatalog(p);
                case "prim_info": return EqOps.PrimInfo(p);
                case "eq_cats": return EqOps.Cats(p);
                case "eq_def": return EqOps.Def(p);
                case "eq_trim": return EqOps.Trim(p);
                case "ports": return EqOps.Ports(p);
                case "conexoes": return EqOps.Conexoes(p);
                case "liga": return EqOps.Liga(p);
                case "noz_part": return EqOps.NozPart(p);
                case "command": return RunCommand(p);
                case "erase": return EraseHandles(p);
                case "set_layer": return SetLayer(p);
                case "save": return Save(p);
                case "lisp": return RunCommand(p);
                default: throw new ArgumentException("op desconhecida: " + op);
            }
        }

        // ------------------------------------------------------------ util
        static Point3d P(JsonElement a) => new Point3d(a[0].GetDouble(), a[1].GetDouble(), a[2].GetDouble());
        static string S(JsonElement o, string k, string d = "") => o.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : d;
        static double D(JsonElement o, string k, double d = 0) => o.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : d;

        static ObjectId Layer(Database db, Transaction tr, string name, short color = 7)
        {
            var lt = (LayerTable)tr.GetObject(db.LayerTableId, OpenMode.ForRead);
            if (lt.Has(name)) return lt[name];
            lt.UpgradeOpen();
            var l = new LayerTableRecord { Name = name };
            l.Color = Autodesk.AutoCAD.Colors.Color.FromColorIndex(Autodesk.AutoCAD.Colors.ColorMethod.ByAci, color);
            var id = lt.Add(l);
            tr.AddNewlyCreatedDBObject(l, true);
            return id;
        }

        static object Batch(JsonElement p, Func<Database, Transaction, BlockTableRecord, JsonElement, Entity> make)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument;
            var db = doc.Database;
            int ok = 0; var errs = new List<string>(); var handles = new List<string>();
            int i = 0;
            using (doc.LockDocument())
            {
                foreach (JsonElement it in p.GetProperty("items").EnumerateArray())
                {
                    using var tr = db.TransactionManager.StartTransaction();
                    try
                    {
                        var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                        Entity e = make(db, tr, ms, it);
                        if (e != null) { handles.Add(e.Handle.ToString()); ok++; }
                        tr.Commit();
                    }
                    catch (System.Exception ex) { errs.Add(i + ": " + ex.GetType().Name + ": " + ex.Message); tr.Abort(); }
                    i++;
                }
            }
            return new { ok, n = i, errors = errs.Take(30).ToList(), handles = handles.Take(5).ToList() };
        }

        static Entity Append(Database db, Transaction tr, BlockTableRecord ms, Entity e, JsonElement it, short color = 256)
        {
            string lay = S(it, "layer", "0");
            Layer(db, tr, lay, (short)D(it, "lcolor", 7));
            e.SetDatabaseDefaults(db);
            e.Layer = lay;
            if (it.TryGetProperty("rgb", out var rgb))
                e.Color = Autodesk.AutoCAD.Colors.Color.FromRgb((byte)rgb[0].GetInt32(), (byte)rgb[1].GetInt32(), (byte)rgb[2].GetInt32());
            ms.AppendEntity(e);
            tr.AddNewlyCreatedDBObject(e, true);
            return e;
        }

        // ------------------------------------------------------------ projeto
        static object AddDrawing(JsonElement p)
        {
            PlantProject prj = PlantApplication.CurrentProject ?? throw new InvalidOperationException("sem projeto aberto");
            string part = S(p, "part", "Piping");
            Project pp = prj.ProjectParts[part] ?? throw new InvalidOperationException("sem parte " + part);
            string file = S(p, "file");
            bool exists = false, illegal = false;
            string guid = pp.AddPnPDrawingFile(file, S(p, "folder", ""), S(p, "title", Path.GetFileNameWithoutExtension(file)), ref exists, ref illegal);
            return new { guid, exists, illegal };
        }

        // ------------------------------------------------------------ catalogo de perfis
        static object CatalogInfo(JsonElement p)
        {
            var c = new Catalog();
            var stds = c.GetShapeStandards().Select(s => s.Name).ToList();
            string std = S(p, "standard", stds.FirstOrDefault() ?? "");
            var types = c.GetShapeTypesInStandard(std).Select(t => new { t.Name, t.PartFamilyId, t.Number }).ToList();
            string fam = S(p, "family", "");
            object sizes = null;
            if (fam != "") sizes = c.GetShapeSizesInFamily(fam).Select(s => new { s.Name, s.Width, s.Height, s.LengthUnit }).Take(400).ToList();
            var mats = c.GetMaterialStandards().Select(m => m.Name).ToList();
            return new { standards = stds, standard = std, types, sizes, materials = mats };
        }

        // ------------------------------------------------------------ estrutura
        static object Members(JsonElement p) => Batch(p, (db, tr, ms, it) =>
        {
            var m = new StructureMember();
            m.SetDatabaseDefaults(db);
            m.SetShape(S(it, "type", "W"), S(it, "size", "W8x40"));
            m.StartPoint = P(it.GetProperty("a"));
            m.EndPoint = P(it.GetProperty("b"));
            if (it.TryGetProperty("rot", out var r)) m.Rotation = r.GetDouble();
            if (S(it, "material") != "") m.MaterialCode = S(it, "material");
            Append(db, tr, ms, m, it);
            try { m.Link(); } catch { }
            return m;
        });

        static object Footings(JsonElement p) => Batch(p, (db, tr, ms, it) =>
        {
            var f = new StructureFooting();
            f.SetDatabaseDefaults(db);
            f.Position = P(it.GetProperty("pos"));
            f.Width = D(it, "w", 36); f.Length = D(it, "l", 36); f.Depth = D(it, "d", 18);
            if (S(it, "material") != "") f.MaterialCode = S(it, "material");
            Append(db, tr, ms, f, it);
            try { f.Link(); } catch { }
            return f;
        });

        static object Gratings(JsonElement p) => Batch(p, (db, tr, ms, it) =>
        {
            StructurePlate g = S(it, "kind", "grating") == "plate" ? new StructurePlate() : new StructureGrating();
            g.SetDatabaseDefaults(db);
            var pts = new Point3dCollection();
            double z = D(it, "z", 0);
            foreach (var q in it.GetProperty("pts").EnumerateArray()) pts.Add(new Point3d(q[0].GetDouble(), q[1].GetDouble(), 0));
            string mode = S(it, "mode", "ecs");
            if (mode == "ecs") { g.SetEcs(Matrix3d.Displacement(new Vector3d(0, 0, z))); g.Coordinates = pts; }
            else if (mode == "pos") { g.Coordinates = pts; g.Position = new Point3d(0, 0, z); }
            else { var p3 = new Point3dCollection(); foreach (Point3d q in pts) p3.Add(new Point3d(q.X, q.Y, z)); g.Coordinates = p3; }
            g.Thickness = D(it, "t", 1.25);
            g.ShapeJustification = S(it, "just", "down") == "up" ? Justification.Up : (S(it, "just", "down") == "center" ? Justification.Center : Justification.Down);
            if (S(it, "material") != "") g.MaterialCode = S(it, "material");
            Append(db, tr, ms, g, it);
            try { g.Link(); } catch { }
            return g;
        });

        // ------------------------------------------------------------ solidos (base para equipamento)
        static object Solids(JsonElement p) => Batch(p, (db, tr, ms, it) =>
        {
            string k = S(it, "kind", "box");
            var s = new Solid3d();
            s.SetDatabaseDefaults(db);
            Point3d a = P(it.GetProperty("a"));
            if (k == "box")
            {
                Point3d b = P(it.GetProperty("b"));
                s.CreateBox(Math.Abs(b.X - a.X), Math.Abs(b.Y - a.Y), Math.Abs(b.Z - a.Z));
                s.TransformBy(Matrix3d.Displacement(new Vector3d((a.X + b.X) / 2, (a.Y + b.Y) / 2, (a.Z + b.Z) / 2)));
            }
            else if (k == "cyl" || k == "cone")
            {
                // eixo de a ate b, raio r (cone: r0 em a, r1 em b)
                Point3d b = P(it.GetProperty("b"));
                Vector3d ax = b - a; double h = ax.Length;
                double r0 = D(it, "r", D(it, "r0", 10)), r1 = k == "cone" ? D(it, "r1", 0) : r0;
                s.CreateFrustum(h, r0, r0, r1);
                // frustum nasce centrado na origem ao longo de Z
                var m = Matrix3d.Displacement(a.GetAsVector() + ax.GetNormal() * (h / 2)) *
                        Matrix3d.Rotation(Vector3d.ZAxis.GetAngleTo(ax.GetNormal()),
                                          Vector3d.ZAxis.IsParallelTo(ax) ? Vector3d.XAxis : Vector3d.ZAxis.CrossProduct(ax.GetNormal()), Point3d.Origin);
                s.TransformBy(m);
            }
            else if (k == "sphere")
            {
                s.CreateSphere(D(it, "r", 10));
                s.TransformBy(Matrix3d.Displacement(a.GetAsVector()));
            }
            else throw new ArgumentException("kind " + k);
            return Append(db, tr, ms, s, it);
        });

        static object Polylines(JsonElement p) => Batch(p, (db, tr, ms, it) =>
        {
            var pts = new Point3dCollection();
            foreach (var q in it.GetProperty("pts").EnumerateArray()) pts.Add(P(q));
            var pl = new Polyline3d(Poly3dType.SimplePoly, pts, false);
            return Append(db, tr, ms, pl, it);
        });

        // ------------------------------------------------------------ consultas
        static object Count(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var byType = new Dictionary<string, int>(); var byLayer = new Dictionary<string, int>();
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
            foreach (ObjectId id in ms)
            {
                string t = id.ObjectClass.DxfName + "/" + id.ObjectClass.Name;
                byType[t] = byType.GetValueOrDefault(t) + 1;
                try { var e = (Entity)tr.GetObject(id, OpenMode.ForRead); byLayer[e.Layer] = byLayer.GetValueOrDefault(e.Layer) + 1; } catch { }
            }
            return new { byType, byLayer, doc = doc.Name };
        }

        static object EraseLayer(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            string lay = S(p, "layer"); int n = 0;
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                foreach (ObjectId id in ms)
                {
                    var e = (Entity)tr.GetObject(id, OpenMode.ForRead);
                    if (string.Equals(e.Layer, lay, StringComparison.OrdinalIgnoreCase)) { e.UpgradeOpen(); e.Erase(); n++; }
                }
                tr.Commit();
            }
            return new { erased = n };
        }

        static object Layers(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                foreach (var it in p.GetProperty("items").EnumerateArray())
                {
                    var id = Layer(db, tr, S(it, "name"), (short)D(it, "color", 7));
                    if (it.TryGetProperty("rgb", out var rgb))
                    {
                        var l = (LayerTableRecord)tr.GetObject(id, OpenMode.ForWrite);
                        l.Color = Autodesk.AutoCAD.Colors.Color.FromRgb((byte)rgb[0].GetInt32(), (byte)rgb[1].GetInt32(), (byte)rgb[2].GetInt32());
                    }
                }
                tr.Commit();
            }
            return new { ok = true };
        }


        // ------------------------------------------------------------ listagem
        static object ListEnts(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            string cls = S(p, "class", ""), lay = S(p, "layer", "");
            long after = Convert.ToInt64(S(p, "after", "0"), 16);
            int max = (int)D(p, "max", 500);
            var o = new List<object>();
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
            foreach (ObjectId id in ms)
            {
                if (id.Handle.Value <= after) continue;
                string dxf = id.ObjectClass.DxfName;
                if (cls != "" && dxf.IndexOf(cls, StringComparison.OrdinalIgnoreCase) < 0 && id.ObjectClass.Name.IndexOf(cls, StringComparison.OrdinalIgnoreCase) < 0) continue;
                var e = (Entity)tr.GetObject(id, OpenMode.ForRead);
                if (lay != "" && !string.Equals(e.Layer, lay, StringComparison.OrdinalIgnoreCase)) continue;
                string ext = "";
                try { var x = e.GeometricExtents; ext = $"{x.MinPoint.X:0.##},{x.MinPoint.Y:0.##},{x.MinPoint.Z:0.##} {x.MaxPoint.X:0.##},{x.MaxPoint.Y:0.##},{x.MaxPoint.Z:0.##}"; } catch { }
                o.Add(new { h = id.Handle.ToString(), c = dxf, layer = e.Layer, ext });
                if (o.Count >= max) break;
            }
            return new { n = o.Count, items = o, handseed = db.Handseed.ToString() };
        }

        // ------------------------------------------------------------ comando sincrono com log de prompts
        static List<string> _log;
        static void LogP(string kind, PromptOptions o) { try { _log?.Add(kind + ": " + o.Message + (o.Keywords.Count > 0 ? " [" + string.Join("/", o.Keywords.Cast<Keyword>().Select(k => k.GlobalName)) + "]" : "")); } catch { } }

        static object RunCommand(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database; var ed = doc.Editor;
            var args = new List<object>();
            foreach (var a in p.GetProperty("args").EnumerateArray())
            {
                if (a.ValueKind == JsonValueKind.Array) args.Add(a.GetArrayLength() == 2 ? new Point3d(a[0].GetDouble(), a[1].GetDouble(), 0) : P(a));
                else if (a.ValueKind == JsonValueKind.Number) args.Add(a.GetDouble());
                else if (a.ValueKind == JsonValueKind.Object && a.TryGetProperty("h", out var hh))
                {
                    var id = db.GetObjectId(false, new Handle(Convert.ToInt64(hh.GetString(), 16)), 0);
                    args.Add(id);
                }
                else args.Add(a.GetString());
            }
            long seed0 = db.Handseed.Value;
            _log = new List<string>();
            PromptPointOptionsEventHandler hp = (s, e) => LogP("point", e.Options);
            PromptKeywordOptionsEventHandler hk = (s, e) => LogP("keyword", e.Options);
            PromptStringOptionsEventHandler hs = (s, e) => LogP("string", e.Options);
            PromptDoubleOptionsEventHandler hd = (s, e) => LogP("double", e.Options);
            PromptDistanceOptionsEventHandler hdi = (s, e) => LogP("distance", e.Options);
            PromptIntegerOptionsEventHandler hi = (s, e) => LogP("integer", e.Options);
            PromptSelectionOptionsEventHandler hsel = (s, e) => { try { _log?.Add("selection: " + e.Options.MessageForAdding); } catch { } };
            PromptEntityOptionsEventHandler hent = (s, e) => LogP("entity", e.Options);
            PromptAngleOptionsEventHandler ha = (s, e) => LogP("angle", e.Options);
            ed.PromptingForPoint += hp; ed.PromptingForKeyword += hk; ed.PromptingForString += hs; ed.PromptingForDouble += hd;
            ed.PromptingForDistance += hdi; ed.PromptingForInteger += hi; ed.PromptingForSelection += hsel; ed.PromptingForEntity += hent; ed.PromptingForAngle += ha;
            string err = null;
            try
            {
                if (S(p, "mode", "command") == "lisp")
                {
                    // (command ...) via ResultBuffer nao; usa Command direto
                    ed.Command(args.ToArray());
                }
                else ed.Command(args.ToArray());
            }
            catch (System.Exception ex) { err = ex.GetType().Name + ": " + ex.Message; }
            finally
            {
                ed.PromptingForPoint -= hp; ed.PromptingForKeyword -= hk; ed.PromptingForString -= hs; ed.PromptingForDouble -= hd;
                ed.PromptingForDistance -= hdi; ed.PromptingForInteger -= hi; ed.PromptingForSelection -= hsel; ed.PromptingForEntity -= hent; ed.PromptingForAngle -= ha;
            }
            var novos = new List<object>();
            using (var tr = db.TransactionManager.StartOpenCloseTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                foreach (ObjectId id in ms)
                {
                    if (id.Handle.Value < seed0 || id.IsErased) continue;
                    novos.Add(new { h = id.Handle.ToString(), c = id.ObjectClass.DxfName });
                }
                if (S(p, "layer") != "" && novos.Count > 0)
                {
                    using (doc.LockDocument())
                    using (var t2 = db.TransactionManager.StartTransaction())
                    {
                        Layer(db, t2, S(p, "layer"), (short)D(p, "lcolor", 7));
                        foreach (dynamic n in novos)
                        {
                            var id = db.GetObjectId(false, new Handle(Convert.ToInt64((string)n.h, 16)), 0);
                            var e = (Entity)t2.GetObject(id, OpenMode.ForWrite); e.Layer = S(p, "layer");
                        }
                        t2.Commit();
                    }
                }
            }
            var log = _log; _log = null;
            return new { err, prompts = log, created = novos };
        }

        static object EraseHandles(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database; int n = 0;
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                foreach (var h in p.GetProperty("handles").EnumerateArray())
                {
                    try { var id = db.GetObjectId(false, new Handle(Convert.ToInt64(h.GetString(), 16)), 0); var e = tr.GetObject(id, OpenMode.ForWrite); e.Erase(); n++; } catch { }
                }
                tr.Commit();
            }
            return new { erased = n };
        }

        static object SetLayer(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database; int n = 0;
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                Layer(db, tr, S(p, "layer"), (short)D(p, "lcolor", 7));
                foreach (var h in p.GetProperty("handles").EnumerateArray())
                {
                    var id = db.GetObjectId(false, new Handle(Convert.ToInt64(h.GetString(), 16)), 0);
                    var e = (Entity)tr.GetObject(id, OpenMode.ForWrite); e.Layer = S(p, "layer"); n++;
                }
                tr.Commit();
            }
            return new { n };
        }

        static object Save(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument;
            doc.Editor.Command("_.QSAVE");
            return new { saved = doc.Name };
        }

        // propriedades .NET de um objeto pelo handle (para investigar estrutura/equipamento)
        static object Props(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var h = new Handle(Convert.ToInt64(S(p, "handle"), 16));
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            var o = tr.GetObject(db.GetObjectId(false, h, 0), OpenMode.ForRead, true);
            var d = new Dictionary<string, string> { ["_type"] = o.GetType().FullName };
            foreach (var pr in o.GetType().GetProperties())
            {
                if (pr.GetIndexParameters().Length > 0) continue;
                try
                {
                    object v = pr.GetValue(o);
                    if (v is Point3dCollection pc) d[pr.Name] = string.Join(" ", pc.Cast<Point3d>().Select(q => q.ToString()));
                    else if (v is Matrix3d mx) d[pr.Name] = string.Join(",", mx.ToArray().Select(x => Math.Round(x, 4)));
                    else d[pr.Name] = Convert.ToString(v);
                } catch (System.Exception ex) { d[pr.Name] = "!" + ex.GetType().Name; }
            }
            return d;
        }
    }
}
