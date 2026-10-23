using System;
using System.Collections.Generic;
using System.Text.Json;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.ProcessPower.PnIDObjects;
using AcadApp = Autodesk.AutoCAD.ApplicationServices.Application;

namespace PlantMcpDispatch
{
    /// <summary>
    /// Rotulos de P&amp;ID (anotacao).
    ///
    /// O PIDANNOTATE da faixa so trabalha um objeto por vez, por clique de
    /// verdade, e nao da para dirigir por script. Aqui a anotacao e montada na
    /// mao e registrada com Asset.AddAnnotation / LineSegment.AddAnnotation,
    /// que e o que cria a linha de classe "Annotation" no banco e a
    /// AnnotationRelationship com o dono. Sem esse registro o bloco vira
    /// entidade AutoCAD crua e a Validation reclama.
    ///
    /// Folha nova nao tem a definicao do bloco ("Valve Label_block",
    /// "Pipeline Tag_block"): clone_blocks traz de uma folha que ja tem.
    ///
    /// Limite conhecido: o rotulo fica desenhado e correto, mas nao e uma
    /// anotacao nativa (IsPnIDAnnotation = false) — nao acompanha mudanca de
    /// tag. O vinculo nativo so sai pelo PIDANNOTATE, em model space.
    /// </summary>
    internal static class AnnotOps
    {
        private static string? GetString(JsonElement p, string nome)
        {
            return p.ValueKind == JsonValueKind.Object
                   && p.TryGetProperty(nome, out JsonElement e)
                   && e.ValueKind == JsonValueKind.String ? e.GetString() : null;
        }

        private static Document Doc()
        {
            return AcadApp.DocumentManager.MdiActiveDocument
                   ?? throw new InvalidOperationException("Nenhum desenho aberto.");
        }

        // ------------------------------------------------------- clone_blocks
        /// <summary>
        /// Traz definicoes de bloco de outro DWG para o desenho atual.
        /// params: { from: "caminho.dwg", blocks: ["Valve Label_block", ...] }
        /// </summary>
        public static object CloneBlocks(JsonElement prms)
        {
            string origem = GetString(prms, "from")
                ?? throw new ArgumentException("Falta 'from' (DWG de origem).");
            var pedidos = new List<string>();
            if (prms.TryGetProperty("blocks", out JsonElement be) && be.ValueKind == JsonValueKind.Array)
            {
                foreach (JsonElement x in be.EnumerateArray())
                {
                    if (x.ValueKind == JsonValueKind.String) pedidos.Add(x.GetString()!);
                }
            }
            if (pedidos.Count == 0) throw new ArgumentException("Falta 'blocks'.");

            Document doc = Doc();
            var jaTinha = new List<string>();
            var trazidos = new List<string>();
            var faltaNaOrigem = new List<string>();

            using (DocumentLock dl = doc.LockDocument())
            {
                var faltando = new List<string>();
                using (Transaction tr = doc.Database.TransactionManager.StartTransaction())
                {
                    var bt = (BlockTable)tr.GetObject(doc.Database.BlockTableId, OpenMode.ForRead);
                    foreach (string n in pedidos)
                    {
                        if (bt.Has(n)) jaTinha.Add(n);
                        else faltando.Add(n);
                    }
                    tr.Commit();
                }

                if (faltando.Count > 0)
                {
                    using (var src = new Database(false, true))
                    {
                        src.ReadDwgFile(origem, FileOpenMode.OpenForReadAndAllShare, true, null);
                        var ids = new ObjectIdCollection();
                        using (Transaction st = src.TransactionManager.StartTransaction())
                        {
                            var sbt = (BlockTable)st.GetObject(src.BlockTableId, OpenMode.ForRead);
                            foreach (string n in faltando)
                            {
                                if (sbt.Has(n)) { ids.Add(sbt[n]); trazidos.Add(n); }
                                else faltaNaOrigem.Add(n);
                            }
                            st.Commit();
                        }
                        if (ids.Count > 0)
                        {
                            var mapa = new IdMapping();
                            src.WblockCloneObjects(ids, doc.Database.BlockTableId, mapa,
                                                   DuplicateRecordCloning.Replace, false);
                        }
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["ja_tinha"] = jaTinha,
                ["trazidos"] = trazidos,
                ["nao_existe_na_origem"] = faltaNaOrigem,
            };
        }

        // ------------------------------------------------------ add_annotation
        /// <summary>
        /// Cria o bloco de rotulo e o registra como anotacao do dono.
        /// params: {
        ///   layer?: "Text",
        ///   items: [ { owner: rowid, block: "Valve Label_block", at: [x,y],
        ///              rotation?: rad, scale?: 1.0,
        ///              attrs?: { "#(TargetObject.Tag)": "HA-1001" } } ]
        /// }
        /// </summary>
        public static object AddAnnotation(JsonElement prms)
        {
            if (prms.ValueKind != JsonValueKind.Object
                || !prms.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
                throw new ArgumentException("Falta 'items'.");
            string camada = GetString(prms, "layer") ?? "Text";

            Document doc = Doc();
            Database db = doc.Database;
            var feitos = new List<object>();
            var falhas = new List<string>();

            using (DocumentLock dl = doc.LockDocument())
            {
                GaranteCamada(db, camada);

                foreach (JsonElement it in items.EnumerateArray())
                {
                    int owner = -1;
                    string? bloco = null;
                    try
                    {
                        owner = it.GetProperty("owner").GetInt32();
                        bloco = it.GetProperty("block").GetString();
                        JsonElement at = it.GetProperty("at");
                        double x = at[0].GetDouble(), y = at[1].GetDouble();
                        double rot = it.TryGetProperty("rotation", out JsonElement r)
                                     && r.ValueKind == JsonValueKind.Number ? r.GetDouble() : 0.0;
                        double esc = it.TryGetProperty("scale", out JsonElement s)
                                     && s.ValueKind == JsonValueKind.Number ? s.GetDouble() : 1.0;

                        var valores = new Dictionary<string, string>();
                        if (it.TryGetProperty("attrs", out JsonElement ae)
                            && ae.ValueKind == JsonValueKind.Object)
                        {
                            foreach (JsonProperty p in ae.EnumerateObject())
                            {
                                if (p.Value.ValueKind == JsonValueKind.String)
                                    valores[p.Name] = p.Value.GetString() ?? "";
                            }
                        }

                        List<ObjectId> donos = Plant3dAccess.Locate(
                            new List<int> { owner }, db, out List<int> achados, out List<int> perdidos);
                        if (donos.Count == 0)
                        {
                            falhas.Add("owner " + owner + " nao encontrado no desenho.");
                            continue;
                        }

                        // duas transacoes de proposito: o LineSegment recusa
                        // AddAnnotation (eNotHandled) quando o bloco ainda nao
                        // foi gravado. Cria e confirma; so depois registra.
                        string handle = "";
                        ObjectId blocoId = ObjectId.Null;
                        using (Transaction tr = db.TransactionManager.StartTransaction())
                        {
                            var bt = (BlockTable)tr.GetObject(db.BlockTableId, OpenMode.ForRead);
                            if (bloco == null || !bt.Has(bloco))
                            {
                                falhas.Add("bloco " + bloco + " nao existe no desenho.");
                                tr.Abort();
                                continue;
                            }

                            var btr = (BlockTableRecord)tr.GetObject(bt[bloco], OpenMode.ForRead);
                            var esp = (BlockTableRecord)tr.GetObject(db.CurrentSpaceId, OpenMode.ForWrite);

                            var br = new BlockReference(new Point3d(x, y, 0), btr.ObjectId);
                            br.Rotation = rot;
                            br.Layer = camada;
                            br.ScaleFactors = new Scale3d(esc, esc, esc);
                            esp.AppendEntity(br);
                            tr.AddNewlyCreatedDBObject(br, true);

                            foreach (ObjectId aid in btr)
                            {
                                var ad = tr.GetObject(aid, OpenMode.ForRead) as AttributeDefinition;
                                if (ad == null || ad.Constant) continue;
                                var ar = new AttributeReference();
                                ar.SetAttributeFromBlock(ad, br.BlockTransform);
                                string valor;
                                if (valores.TryGetValue(ad.Tag, out valor)) ar.TextString = valor;
                                ar.Layer = camada;
                                br.AttributeCollection.AppendAttribute(ar);
                                tr.AddNewlyCreatedDBObject(ar, true);
                            }

                            handle = br.Handle.ToString();
                            blocoId = br.ObjectId;
                            tr.Commit();
                        }

                        // promove o bloco a anotacao de P&ID. Sem isso o
                        // LineSegment recusa com eNotHandled: ele so aceita
                        // entidade que o Plant 3D ja reconheca como anotacao.
                        bool promovido = false;
                        string? erroProm = null;
                        try
                        {
                            var an = new PnIDAnnotation(blocoId);
                            promovido = PnIDAnnotationUtils.IsPnIDAnnotation(blocoId);
                        }
                        catch (Exception exProm) { erroProm = exProm.Message; }

                        bool registrado = false;
                        string? erroReg = null;
                        try
                        {
                            using (Transaction tr2 = db.TransactionManager.StartTransaction())
                            {
                                DBObject dono = tr2.GetObject(donos[0], OpenMode.ForWrite);
                                Asset? asset = dono as Asset;
                                LineSegment? seg = dono as LineSegment;
                                if (asset != null) { asset.AddAnnotation(blocoId); registrado = true; }
                                else if (seg != null) { seg.AddAnnotation(blocoId); registrado = true; }
                                else erroReg = "tipo " + dono.GetType().Name + " nao aceita anotacao";
                                tr2.Commit();
                            }
                        }
                        catch (Exception exReg)
                        {
                            erroReg = exReg.Message;
                        }
                        // o bloco fica mesmo sem registro: o rotulo aparece e o
                        // vinculo pode ser refeito depois pela interface.
                        if (!registrado)
                            falhas.Add("owner " + owner + ": bloco criado, promovido=" + promovido
                                       + " (" + erroProm + "), NAO registrado (" + erroReg + ")");

                        feitos.Add(new Dictionary<string, object?>
                        {
                            ["owner"] = owner,
                            ["block"] = bloco,
                            ["handle"] = handle,
                            ["promovido"] = promovido,
                            ["registrado"] = registrado,
                            ["at"] = new[] { x, y },
                        });
                    }
                    catch (Exception ex)
                    {
                        falhas.Add("owner " + owner + " / " + bloco + ": " + ex.Message);
                    }
                }
            }

            return new Dictionary<string, object?>
            {
                ["pedidos"] = items.GetArrayLength(),
                ["feitos"] = feitos,
                ["failures"] = falhas,
            };
        }

        // ---------------------------------------------------- check_annotation
        /// <summary>
        /// Diz se cada entidade (por handle) e reconhecida como anotacao de P&amp;ID.
        /// params: { handles: ["175E", ...] }
        /// </summary>
        public static object CheckAnnotation(JsonElement prms)
        {
            var saida = new List<object>();
            Document doc = Doc();
            Database db = doc.Database;
            using (DocumentLock dl = doc.LockDocument())
            using (Transaction tr = db.TransactionManager.StartTransaction())
            {
                if (prms.TryGetProperty("handles", out JsonElement he)
                    && he.ValueKind == JsonValueKind.Array)
                {
                    foreach (JsonElement x in he.EnumerateArray())
                    {
                        string hs = x.GetString() ?? "";
                        try
                        {
                            var hd = new Handle(Convert.ToInt64(hs, 16));
                            ObjectId id = db.GetObjectId(false, hd, 0);
                            saida.Add(new Dictionary<string, object?>
                            {
                                ["handle"] = hs,
                                ["anotacao"] = PnIDAnnotationUtils.IsPnIDAnnotation(id),
                            });
                        }
                        catch (Exception ex)
                        {
                            saida.Add(new Dictionary<string, object?>
                            {
                                ["handle"] = hs, ["erro"] = ex.Message,
                            });
                        }
                    }
                }
                tr.Commit();
            }
            return new Dictionary<string, object?> { ["itens"] = saida };
        }

        private static void GaranteCamada(Database db, string nome)
        {
            using (Transaction tr = db.TransactionManager.StartTransaction())
            {
                var lt = (LayerTable)tr.GetObject(db.LayerTableId, OpenMode.ForRead);
                if (!lt.Has(nome))
                {
                    lt.UpgradeOpen();
                    var ltr = new LayerTableRecord();
                    ltr.Name = nome;
                    lt.Add(ltr);
                    tr.AddNewlyCreatedDBObject(ltr, true);
                }
                tr.Commit();
            }
        }
    }
}
