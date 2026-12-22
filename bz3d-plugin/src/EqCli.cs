using System;
using System.Linq;
using System.Reflection;
using Autodesk.AutoCAD.Runtime;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Application;

[assembly: CommandClass(typeof(Bz3d.EqCli))]

namespace Bz3d
{
    /// <summary>
    /// Exponhe os comandos internos de equipamento do Plant 3D (grupo PLANT_INTERNAL_COMMANDS,
    /// que o AutoCAD recusa como "Unknown command") com nomes publicos, para poder
    /// alimentar os prompts por Editor.Command.
    /// </summary>
    public class EqCli
    {
        static void Chama(string metodo)
        {
            var asm = AppDomain.CurrentDomain.GetAssemblies().FirstOrDefault(a => a.GetName().Name == "PnP3dEquipmentUI")
                      ?? Assembly.LoadFrom(System.IO.Path.Combine(System.IO.Path.GetDirectoryName(typeof(Autodesk.ProcessPower.PnP3dObjects.Equipment).Assembly.Location), "PnP3dEquipmentUI.dll"));
            var t = asm.GetType("Autodesk.ProcessPower.PnP3dEquipmentUI.Commands", true);
            try { t.GetMethod(metodo, BindingFlags.Public | BindingFlags.Static).Invoke(null, null); }
            catch (TargetInvocationException ex)
            {
                var e = ex.InnerException ?? ex;
                System.IO.File.WriteAllText(@"C:\temp\bz3d_eq_err.txt", e.ToString());
                AcApp.DocumentManager.MdiActiveDocument.Editor.WriteMessage("\nBZ3D EQ erro: " + e.GetType().Name + ": " + e.Message);
            }
        }
        [CommandMethod(Versao.CMD + "EQC", CommandFlags.Modal | CommandFlags.UsePickSet)] public static void Create() => Chama("eqCreateCLI");
        [CommandMethod(Versao.CMD + "EQM", CommandFlags.Modal | CommandFlags.UsePickSet)] public static void Modify() => Chama("eqModifyCLI");
        [CommandMethod(Versao.CMD + "EQCM", CommandFlags.Modal | CommandFlags.UsePickSet)] public static void CreateModify() => Chama("eqCreateModifyCLI");
        [CommandMethod(Versao.CMD + "EQT", CommandFlags.Modal)] public static void SelType() => Chama("eqSelectTypeCLI");
    }
}
