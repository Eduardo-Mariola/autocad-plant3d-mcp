using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.ProcessPower.ACPUtils;
using Autodesk.ProcessPower.PnP3dEquipment;
using Autodesk.ProcessPower.PnP3dObjects;
using Autodesk.ProcessPower.PnP3dDataLinks;
using Autodesk.ProcessPower.PlantInstance;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Application;

namespace Bz3d
{
    /// <summary>Equipamento parametrico do Plant 3D (o mesmo caminho do dialogo Create Equipment).</summary>
    internal static class EqOps
    {
        static string S(JsonElement o, string k, string d = "") => o.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : d;
        static double D(JsonElement o, string k, double d = 0) => o.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : d;

        static object Params(ParameterList pl) => pl == null ? null : pl.Cast<ParameterInfo>().Select(p => new { p.Name, p.DisplayName, p.Value, p.Type, hidden = p.IsHidden() }).ToList();

        static object Brief(EquipmentType e) => new
        {
            e.Name, e.DisplayName, e.Type, e.SubType, e.PartType, e.PartSubType,
            parametric = e.IsParametricEquipment(), vertical = e.IsVerticalEquipment(),
            cats = e.Categories?.Select(c => c.Name).ToList(), nozzles = e.Nozzles?.Count ?? 0
        };

        static EquipmentHelper _h;
        static EquipmentHelper Helper()
        {
            if (_h == null) { _h = new EquipmentHelper(); try { _h.LoadContentPackages(); } catch { } }
            return _h;
        }

        public static object Types(JsonElement p)
        {
            var h = Helper();
            var prim = new List<object>();
            try { foreach (DictionaryEntry kv in (IDictionary)EquipmentPrimitives.GetPrimitives()) prim.Add(kv.Key?.ToString() + " = " + kv.Value?.ToString()); } catch (System.Exception ex) { prim.Add("!" + ex.Message); }
            return new
            {
                folder = h.EquipmentPackageFolder, ext = h.EquipmentPackageExtension, tfolder = h.EquipmentTemplateFolder,
                packages = h.EquipmentPackages.Select(Brief).ToList(), primitives = prim
            };
        }

        static EquipmentType Find(string name)
        {
            var h = Helper();
            var e = h.EquipmentPackages.FirstOrDefault(x => string.Equals(x.Name, name, StringComparison.OrdinalIgnoreCase))
                 ?? h.EquipmentPackages.FirstOrDefault(x => string.Equals(x.DisplayName, name, StringComparison.OrdinalIgnoreCase))
                 ?? h.EquipmentPackages.FirstOrDefault(x => string.Equals(x.PartSubType, name, StringComparison.OrdinalIgnoreCase));
            if (e == null) throw new ArgumentException("tipo de equipamento nao encontrado: " + name);
            return e;
        }

        static object Full(EquipmentType e) => new
        {
            brief = Brief(e), e.EquipmentTag, e.Elevation, e.LengthUnit, e.PackageFileName,
            parameters = Params(e.Parameters),
            categories = e.Categories?.Select(c => new { c.Name, c.DisplayName, c.NumberOfOutlets, parameters = Params(c.Parameters) }).ToList(),
            nozzles = e.Nozzles?.Select(n => new { n.Name, n.DisplayName, n.PortName, n.PortIndex, n.LocationIndex, n.PartSubType, n.EndType, n.PressureClass, n.Facing, size = n.NozzleSize.ToString(), n.NozzleTag, parameters = Params(n.Parameters), types = n.NozzleTypes?.Select(t => t.PartSubType + "/" + t.EndType + "/" + t.DisplayName).ToList(), guids = n.PortGUIDs }).ToList(),
            props = e.PartProperties?.Cast<PropertyInfo>().Select(q => q.Name + "=" + q.Value).ToList(),
            def = e.ToDefinitionString()
        };

        public static object Info(JsonElement p)
        {
            var e = (EquipmentType)Find(S(p, "type")).Clone();
            if (p.TryGetProperty("project", out var pr) && pr.GetBoolean()) e = Helper().MakeEquipmentForProject(e);
            return Full(e);
        }

        // aplica {"Nome": valor} em uma ParameterList
        static List<string> Apply(ParameterList pl, JsonElement vals)
        {
            var miss = new List<string>();
            if (vals.ValueKind != JsonValueKind.Object || pl == null) return miss;
            foreach (var kv in vals.EnumerateObject())
            {
                var pi = pl.Cast<ParameterInfo>().FirstOrDefault(x => string.Equals(x.Name, kv.Name, StringComparison.OrdinalIgnoreCase)
                                                                   || string.Equals(x.DisplayName, kv.Name, StringComparison.OrdinalIgnoreCase));
                if (pi == null) { miss.Add(kv.Name); continue; }
                pi.Value = kv.Value.ValueKind == JsonValueKind.Number ? kv.Value.GetDouble().ToString(System.Globalization.CultureInfo.InvariantCulture) : kv.Value.ToString();
            }
            return miss;
        }

        public static object Create(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var h = Helper();
            var prj = PlantApplication.CurrentProject;
            var dlm = prj.ProjectParts["Piping"].DataLinksManager;
            var dlm3d = DataLinksManager3d.Get3dManager(dlm);
            var res = new List<object>();
            using (doc.LockDocument())
            {
                foreach (var it in p.GetProperty("items").EnumerateArray())
                {
                    try
                    {
                        var eqt = (EquipmentType)Find(S(it, "type")).Clone();
                        eqt = h.MakeEquipmentForProject(eqt);
                        var miss = new List<string>();
                        if (it.TryGetProperty("params", out var pv)) miss.AddRange(Apply(eqt.Parameters, pv));
                        // categorias (trims): [{"name": "...", "params": {...}}] na ordem; "add": true acrescenta uma primitiva
                        if (it.TryGetProperty("cats", out var cv) && cv.ValueKind == JsonValueKind.Array)
                        {
                            int i = 0;
                            var prims = (IDictionary)EquipmentPrimitives.GetPrimitives();
                            foreach (var c in cv.EnumerateArray())
                            {
                                if (S(c, "add") != "")
                                {
                                    var ci = (CategoryInfo)((CategoryInfo)prims[S(c, "add")]).Clone();
                                    int at = (int)D(c, "at", eqt.Categories.Count);
                                    eqt.Categories.Insert(Math.Min(at, eqt.Categories.Count), ci);
                                    miss.AddRange(Apply(ci.Parameters, c.TryGetProperty("params", out var ap) ? ap : default).Select(m => "add." + m));
                                    continue;
                                }
                                if (i < eqt.Categories.Count) miss.AddRange(Apply(eqt.Categories[i].Parameters, c.TryGetProperty("params", out var cp) ? cp : default).Select(m => "cat" + i + "." + m));
                                i++;
                            }
                        }
                        if (S(it, "tag") != "") eqt.EquipmentTag = S(it, "tag");
                        try { h.InitTagRelatedProperties(eqt); } catch { }
                        // bocais: [{"index": n, "params": {...}, "loc": n}]
                        if (it.TryGetProperty("nozzles", out var nz) && nz.ValueKind == JsonValueKind.Array)
                        {
                            // "clear_nozzles": true -> tira os bocais que vem no modelo; ficam so os da lista, na ordem
                            if (it.TryGetProperty("clear_nozzles", out var cn) && cn.ValueKind == JsonValueKind.True)
                                eqt.Nozzles.Clear();
                            foreach (var n in nz.EnumerateArray())
                            {
                                NozzleInfo ni;
                                int idx = (int)D(n, "index", -1);
                                if (idx >= 0 && idx < eqt.Nozzles.Count) ni = eqt.Nozzles[idx];
                                else
                {
                    ni = h.NewNozzle(eqt, h.NewNozzleIndex(eqt), S(n, "name", "N" + (eqt.Nozzles.Count + 1)));
                    if (!eqt.Nozzles.Contains(ni)) eqt.Nozzles.Add(ni);
                }
                                if (n.TryGetProperty("loc", out var lc)) h.SetNozzleLocation(eqt, ni, lc.GetInt32());
                                if (n.TryGetProperty("params", out var np)) miss.AddRange(Apply(ni.Parameters, np).Select(m => "noz." + m));
                                if (S(n, "guid") != "") h.SetNozzlePart(eqt, ni, S(n, "guid"));
                                else if (D(n, "nd", 0) > 0)
                                {
                                    var g = NozzleGuid(S(n, "subtype", "StraightNozzle"), D(n, "nd", 2), S(n, "units", "in"), S(n, "end", "FL"), S(n, "class", "300"), S(n, "facing", "RF"));
                                    if (g == null) miss.Add("noz.catalogo:" + D(n, "nd", 0));
                                    else if (!h.SetNozzlePart(eqt, ni, g))
                                        miss.Add("noz.setpart:" + g);
                                }
                            }
                        }
                        PartSizeProperties part; PartSizePropertiesCollection nparts;
                        Equipment ent = h.CreateEquipmentEntity(eqt, null, 1.0, db, out part, out nparts);
                        var pos = it.GetProperty("pos");
                        using (var tr = db.TransactionManager.StartTransaction())
                        {
                            ent.Position = new Point3d(pos[0].GetDouble(), pos[1].GetDouble(), pos[2].GetDouble());
                            if (it.TryGetProperty("rot", out var r)) ent.Rotation = r.GetDouble();
                            var lay = S(it, "layer", "");
                            if (lay != "") { Cmds_Layer(db, tr, lay); ent.Layer = lay; }
                            using (var adder = new PipingObjectAdder(dlm3d, db))
                            {
                                adder.Add(part, ent, nparts);
                            }
                            // o adder anexa ao model space; registrar na transacao para o objeto ser fechado no Commit
                            if (ent.ObjectId.IsNull)
                            {
                                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                                ms.AppendEntity(ent);
                            }
                            tr.AddNewlyCreatedDBObject(ent, true);
                            tr.Commit();
                        }
                        string ext = "";
                        try { var x = ent.GeometricExtents; ext = x.MinPoint + " " + x.MaxPoint; } catch { }
                        res.Add(new { tag = S(it, "tag"), h = ent.ObjectId.Handle.ToString(), miss, ext, nozzles = eqt.Nozzles.Count, subparts = ent.NumSubParts,
                                      nz = eqt.Nozzles.Select(q => q.Name + ":" + q.NozzleSize.ToString() + ":" + q.PartSizeRecordId + ":" + q.LocationIndex).ToList(), nparts = nparts?.Count ?? -1 });
                    }
                    catch (System.Exception ex) { res.Add(new { tag = S(it, "tag"), error = ex.GetType().Name + ": " + ex.Message + " @ " + (ex.StackTrace ?? "").Split('\n').FirstOrDefault()?.Trim() }); }
                }
            }
            return res;
        }


        static string PV(Autodesk.ProcessPower.PartsRepository.Part pt, string k) { try { return Convert.ToString(pt[k]); } catch { return null; } }

        // registro de tamanho do catalogo de bocais (o mesmo tipo de id que a bomba padrao traz)
        public static string NozzleGuid(string sub, double nd, string units, string end, string cls, string facing)
        {
            var rep = Helper().NozzleRepository;
            var res = rep.SelectParts("Nozzle", new Autodesk.ProcessPower.PartsRepository.NominalDiameter(units, nd), end);
            Autodesk.ProcessPower.PartsRepository.Part pt, best = null; int bestScore = -1;
            while ((pt = res.NextPart()) != null)
            {
                int sc = 0;
                if (string.Equals(PV(pt, "PartSubType"), sub, StringComparison.OrdinalIgnoreCase)) sc += 4;
                if (cls != "" && string.Equals(PV(pt, "PressureClass"), cls, StringComparison.OrdinalIgnoreCase)) sc += 2;
                if (facing != "" && string.Equals(PV(pt, "Facing"), facing, StringComparison.OrdinalIgnoreCase)) sc += 1;
                if (sc > bestScore) { bestScore = sc; best = pt; }
            }
            return best?.PartGuid;
        }

        public static object NozPart(JsonElement p)
        {
            var rep = Helper().NozzleRepository;
            var o = new List<object>();
            if (S(p, "guid") != "")
            {
                var pt = rep.FindPart(S(p, "guid"));
                if (pt != null) o.Add(pt.PropertyNames.Cast<string>().ToDictionary(k => k, k => PV(pt, k)));
            }
            else
            {
                var res = rep.SelectParts("Nozzle", new Autodesk.ProcessPower.PartsRepository.NominalDiameter(S(p, "units", "in"), D(p, "nd", 2)), S(p, "end", "FL"));
                Autodesk.ProcessPower.PartsRepository.Part pt; int n = 0;
                while ((pt = res.NextPart()) != null && n++ < (int)D(p, "max", 5))
                    o.Add(new { pt.PartGuid, sub = PV(pt, "PartSubType"), cls = PV(pt, "PressureClass"), fac = PV(pt, "Facing"), nd = PV(pt, "NominalDiameter"), desc = PV(pt, "PartSizeLongDesc") });
            }
            return o;
        }

        public static string NozzleGuidOld(string sub, double nd, string units, string end, string cls, string facing)
        {
            var rows = NozzleInfo.SelectFromNozzleCatalog(Helper().NozzleRepository, sub, new Autodesk.ProcessPower.PartsRepository.NominalDiameter(units, nd), end, cls, facing);
            if (rows == null || rows.Length == 0) return null;
            return rows[0].RowGuid.ToString();
        }

        public static object NozCatalog(JsonElement p)
        {
            var rows = NozzleInfo.SelectFromNozzleCatalog(Helper().NozzleRepository, S(p, "subtype", "StraightNozzle"),
                new Autodesk.ProcessPower.PartsRepository.NominalDiameter(S(p, "units", "in"), D(p, "nd", 2)), S(p, "end", ""), S(p, "class", ""), S(p, "facing", ""));
            var o = new List<object>();
            foreach (var r in (rows ?? new Autodesk.ProcessPower.DataObjects.PnPRow[0]).Take((int)D(p, "max", 5)))
            {
                var d = new Dictionary<string, string> { ["_guid"] = r.RowGuid.ToString(), ["_class"] = r.ClassName };
                foreach (Autodesk.ProcessPower.DataObjects.PnPColumn c in r.Table.Columns)
                {
                    try { var v = r[c.Name]; if (v != null && v.ToString() != "") d[c.Name] = v.ToString(); } catch { }
                }
                o.Add(d);
            }
            return new { n = rows?.Length ?? 0, rows = o };
        }

        static ObjectId IdOf(Database db, string h)
        {
            return db.GetObjectId(false, new Handle(Convert.ToInt64(h, 16)), 0);
        }

        /// eq_cats: categorias (primitivas/trims) de um equipamento ja no desenho
        public static object Cats(JsonElement p)
        {
            var db = AcApp.DocumentManager.MdiActiveDocument.Database;
            var eqt = Helper().RetrieveEquipmentFromInstance(IdOf(db, S(p, "h")), true);
            return new { eqt.EquipmentTag, cats = eqt.Categories.Select((c, i) => new { i, c.Name, c.DisplayName, parameters = Params(c.Parameters) }).ToList() };
        }

        /// eq_def: tudo do equipamento no desenho (tipo, parametros, categorias, bocais, propriedades, definicao serializada)
        public static object Def(JsonElement p)
        {
            var db = AcApp.DocumentManager.MdiActiveDocument.Database;
            var id = IdOf(db, S(p, "h"));
            var eqt = Helper().RetrieveEquipmentFromInstance(id, true);
            string cls = "", xd = "";
            using (var tr = db.TransactionManager.StartOpenCloseTransaction())
            {
                var e = (Entity)tr.GetObject(id, OpenMode.ForRead);
                cls = e.GetType().FullName + " / " + e.GetRXClass().Name;
                var props = e.GetType().GetProperties().Where(q => q.GetIndexParameters().Length == 0)
                    .Select(q => { try { return q.Name + "=" + q.GetValue(e); } catch { return q.Name + "=?"; } }).ToList();
                xd = string.Join("\n", props);
            }
            return new { cls, entprops = xd, full = Full(eqt) };
        }

        /// eq_trim: acrescenta/remove trims num equipamento existente sem recria-lo (mantem bocais e ligacoes)
        /// {"h": "..", "remove": ["NomeCategoria"...], "add": [{"key": "<primitiva>", "params": {...}}]}
        public static object Trim(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var h = Helper();
            using (doc.LockDocument())
            {
                var id = IdOf(db, S(p, "h"));
                var eqt = h.RetrieveEquipmentFromInstance(id, true);
                int removed = 0;
                if (p.TryGetProperty("remove", out var rm) && rm.ValueKind == JsonValueKind.Array)
                {
                    var nomes = rm.EnumerateArray().Select(x => x.GetString()).ToList();
                    for (int i = eqt.Categories.Count - 1; i >= 0; i--)
                        if (nomes.Contains(eqt.Categories[i].Name)) { eqt.Categories.RemoveAt(i); removed++; }
                }
                var miss = new List<string>();
                var prims = (IDictionary)EquipmentPrimitives.GetPrimitives();
                if (p.TryGetProperty("add", out var ad) && ad.ValueKind == JsonValueKind.Array)
                    foreach (var c in ad.EnumerateArray())
                    {
                        var ci = (CategoryInfo)((CategoryInfo)prims[S(c, "key")]).Clone();
                        miss.AddRange(Apply(ci.Parameters, c.TryGetProperty("params", out var cp) ? cp : default));
                        int at = (int)D(c, "at", eqt.Categories.Count);
                        eqt.Categories.Insert(Math.Min(at, eqt.Categories.Count), ci);
                    }
                h.UpdateEquipmentEntity(id, eqt, null, 1.0);
                string ext = "";
                using (var tr = db.TransactionManager.StartOpenCloseTransaction())
                {
                    try { var e = (Entity)tr.GetObject(id, OpenMode.ForRead); var x = e.GeometricExtents; ext = x.MinPoint + " " + x.MaxPoint; } catch { }
                }
                return new { removed, cats = eqt.Categories.Count, miss, ext };
            }
        }

        public static object PrimInfo(JsonElement p)
        {
            var prims = (IDictionary)EquipmentPrimitives.GetPrimitives();
            var o = new Dictionary<string, object>();
            foreach (var k in p.GetProperty("keys").EnumerateArray())
            {
                var ci = (CategoryInfo)prims[k.GetString()];
                o[k.GetString()] = ci == null ? null : new { ci.Name, ci.DisplayName, ci.NumberOfOutlets, parameters = Params(ci.Parameters) };
            }
            return o;
        }


        /// conexoes: para cada Part do espaco do modelo, portas SEM ligacao (Pair + ConnectionManager.IsConnected)
        public static object Conexoes(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var o = new List<object>(); int nPart = 0, nPort = 0;
            var cm = new ConnectionManager();
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
            foreach (ObjectId id in ms)
            {
                var part = tr.GetObject(id, OpenMode.ForRead) as Part;
                if (part == null) continue;
                nPart++;
                var soltas = new List<object>(); var lig = new List<string>();
                foreach (Port pt in (IEnumerable)part.GetPorts(PortType.Both))
                {
                    nPort++;
                    var pr = new Pair { ObjectId = id, Port = pt };
                    bool c = false; try { c = cm.IsConnected(pr); } catch { }
                    var ps = pt.Position;
                    if (!c) soltas.Add(new { pt.Name, pos = new[] { Math.Round(ps.X, 2), Math.Round(ps.Y, 2), Math.Round(ps.Z, 2) } });
                    else lig.Add(pt.Name);
                }
                if (soltas.Count > 0 || p.TryGetProperty("todos", out _))
                    o.Add(new { h = id.Handle.ToString(), cls = id.ObjectClass.DxfName, layer = part.Layer, soltas, lig });
            }
            return new { nPart, nPort, itens = o };
        }

        /// liga: toda porta solta de tubo que coincide (tol pol) com porta solta de equipamento/outra peca -> ConnectionManager.Connect
        public static object Liga(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            double tol = p.TryGetProperty("tol", out var t) ? t.GetDouble() : 0.05;
            var cm = new ConnectionManager();
            var soltas = new List<(ObjectId id, Port pt, bool eq)>();
            int ok = 0, nao = 0, stale = 0; var erros = new List<string>();
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                foreach (ObjectId id in ms)
                {
                    var part = tr.GetObject(id, OpenMode.ForRead) as Part;
                    if (part == null) continue;
                    foreach (Port pt in (IEnumerable)part.GetPorts(PortType.Both))
                    {
                        var pr0 = new Pair { ObjectId = id, Port = pt };
                        bool c = false; try { c = cm.IsConnected(pr0); } catch { }
                        if (c)
                        {   // ligacao velha com peca apagada conta como solta (bocal de equipamento guarda a ligacao do tubo apagado)
                            try { var o = cm.GetConnectedPairAt(pr0); if (o == null || o.ObjectId.IsNull || o.ObjectId.IsErased) { try { cm.Disconnect(id, o?.ObjectId ?? ObjectId.Null); } catch { } c = false; stale++; } } catch { }
                        }
                        if (!c) soltas.Add((id, pt, part is Equipment));
                    }
                }
                var usado = new HashSet<int>();
                for (int i = 0; i < soltas.Count; i++)
                {
                    if (soltas[i].eq || usado.Contains(i)) continue;
                    for (int j = 0; j < soltas.Count; j++)
                    {
                        if (j == i || usado.Contains(j) || soltas[j].id == soltas[i].id) continue;
                        if (soltas[i].pt.Position.DistanceTo(soltas[j].pt.Position) > tol) continue;
                        var a = new Pair { ObjectId = soltas[i].id, Port = soltas[i].pt };
                        var b = new Pair { ObjectId = soltas[j].id, Port = soltas[j].pt };
                        try
                        {
                            if (!cm.CanConnect(a, b)) { nao++; erros.Add(soltas[i].id.Handle + "->" + soltas[j].id.Handle + " CanConnect=false"); continue; }
                            cm.Connect(a, b); ok++; usado.Add(i); usado.Add(j); break;
                        }
                        catch (System.Exception ex) { nao++; erros.Add(soltas[i].id.Handle + ": " + ex.Message); }
                    }
                }
                tr.Commit();
            }
            return new { soltas = soltas.Count, velhas = stale, ligadas = ok, falhas = nao, erros = erros.Take(30) };
        }

        public static object Ports(JsonElement p)
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument; var db = doc.Database;
            var o = new List<object>();
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            foreach (var hh in p.GetProperty("handles").EnumerateArray())
            {
                var id = db.GetObjectId(false, new Autodesk.AutoCAD.DatabaseServices.Handle(Convert.ToInt64(hh.GetString(), 16)), 0);
                var part = tr.GetObject(id, OpenMode.ForRead) as Part;
                if (part == null) { o.Add(new { h = hh.GetString(), error = "nao e Part" }); continue; }
                var lst = new List<object>();
                void Add(PortCollection pc, string sub, Matrix3d? m)
                {
                    foreach (Port pt in (IEnumerable)pc)
                    {
                        string nd = ""; try { nd = pt.NominalDiameter.ToString(); } catch { }
                        var ps = pt.Position; var dv = pt.Direction;
                        if (m.HasValue) { ps = ps.TransformBy(m.Value); dv = dv.TransformBy(m.Value); }
                        lst.Add(new { sub, pt.Name, pos = new[] { Math.Round(ps.X, 3), Math.Round(ps.Y, 3), Math.Round(ps.Z, 3) },
                                      raw = new[] { Math.Round(pt.Position.X, 3), Math.Round(pt.Position.Y, 3), Math.Round(pt.Position.Z, 3) },
                                      dir = new[] { Math.Round(dv.X, 4), Math.Round(dv.Y, 4), Math.Round(dv.Z, 4) }, nd, end = pt.EndType });
                    }
                }
                Add(part.GetPorts(PortType.Both), "", null);
                if (part is Equipment eq)
                {
                    int k = 0;
                    foreach (NozzleSubPart sp in (IEnumerable)eq.AllSubParts)
                    {
                        Add(sp.GetPorts(PortType.Both), "N" + k + ":" + sp.Index, p.TryGetProperty("ecs", out var e) && e.GetBoolean() ? eq.Ecs : (Matrix3d?)null);
                        k++;
                    }
                }
                o.Add(new { h = hh.GetString(), cls = id.ObjectClass.DxfName, ports = lst });
            }
            return o;
        }

        static void Cmds_Layer(Database db, Transaction tr, string name)
        {
            var lt = (LayerTable)tr.GetObject(db.LayerTableId, OpenMode.ForRead);
            if (lt.Has(name)) return;
            lt.UpgradeOpen();
            var l = new LayerTableRecord { Name = name };
            lt.Add(l); tr.AddNewlyCreatedDBObject(l, true);
        }
    }
}
