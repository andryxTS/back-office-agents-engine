.assembly extern mscorlib
{
    .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
    .ver 4:0:0:0
}

.assembly extern AntigravityShellImpl
{
    .ver 0:0:0:0
}

.assembly AntigravityShellShim
{
    .ver 1:0:0:0
}

.module AntigravityShellShim.dll
.imagebase 0x00400000
.file alignment 0x00000200
.stackreserve 0x00100000
.subsystem 0x0003
.corflags 0x00000000

.vtfixup [1] int64 fromunmanaged at VT_01
.vtfixup [1] int64 fromunmanaged at VT_02

.data VT_01 = int64(0)
.data VT_02 = int64(0)

.class private abstract auto ansi sealed beforefieldinit AntigravityShellShim.Resolver
    extends [mscorlib]System.Object
{
    .field private static bool s_initialized

    .method public static void EnsureInitialized() cil managed
    {
        .maxstack 3
        ldsfld bool AntigravityShellShim.Resolver::s_initialized
        brtrue.s ALREADY_INIT

        ldc.i4.1
        stsfld bool AntigravityShellShim.Resolver::s_initialized

        call class [mscorlib]System.AppDomain [mscorlib]System.AppDomain::get_CurrentDomain()
        ldnull
        ldftn class [mscorlib]System.Reflection.Assembly AntigravityShellShim.Resolver::OnAssemblyResolve(object, class [mscorlib]System.ResolveEventArgs)
        newobj instance void [mscorlib]System.ResolveEventHandler::.ctor(object, native int)
        callvirt instance void [mscorlib]System.AppDomain::add_AssemblyResolve(class [mscorlib]System.ResolveEventHandler)

    ALREADY_INIT:
        ret
    }

    .method private static class [mscorlib]System.Reflection.Assembly OnAssemblyResolve(object sender, class [mscorlib]System.ResolveEventArgs args) cil managed
    {
        .maxstack 4
        .locals init (
            [0] string name,
            [1] int32 commaIdx,
            [2] string asmDir,
            [3] string candidate
        )

        ldarg.1
        brfalse.s RET_NULL

        ldarg.1
        callvirt instance string [mscorlib]System.ResolveEventArgs::get_Name()
        stloc.0
        ldloc.0
        brfalse.s RET_NULL

        ldloc.0
        ldc.i4.s 44 // ','
        callvirt instance int32 [mscorlib]System.String::IndexOf(char)
        stloc.1
        ldloc.1
        ldc.i4.0
        ble.s CHECK_NAME

        ldloc.0
        ldc.i4.0
        ldloc.1
        callvirt instance string [mscorlib]System.String::Substring(int32, int32)
        stloc.0

    CHECK_NAME:
        ldloc.0
        ldstr "AntigravityShellImpl"
        ldc.i4.5 // StringComparison.OrdinalIgnoreCase
        call bool [mscorlib]System.String::Equals(string, string, valuetype [mscorlib]System.StringComparison)
        brfalse.s RET_NULL

        call class [mscorlib]System.Reflection.Assembly [mscorlib]System.Reflection.Assembly::GetExecutingAssembly()
        callvirt instance string [mscorlib]System.Reflection.Assembly::get_Location()
        call string [mscorlib]System.IO.Path::GetDirectoryName(string)
        stloc.2

        ldloc.2
        ldstr "AntigravityShellImpl.dll"
        call string [mscorlib]System.IO.Path::Combine(string, string)
        stloc.3

        ldloc.3
        call bool [mscorlib]System.IO.File::Exists(string)
        brfalse.s RET_NULL

        ldloc.3
        call class [mscorlib]System.Reflection.Assembly [mscorlib]System.Reflection.Assembly::LoadFrom(string)
        ret

    RET_NULL:
        ldnull
        ret
    }

    .method public static int32 CallDllGetClassObject(native int rclsid, native int riid, native int ppv) cil managed noinlining
    {
        .maxstack 3
        ldarg.0
        ldarg.1
        ldarg.2
        call int32 [AntigravityShellImpl]AntigravityShell.ComEntry::DllGetClassObject(native int, native int, native int)
        ret
    }

    .method public static int32 CallDllCanUnloadNow() cil managed noinlining
    {
        .maxstack 1
        call int32 [AntigravityShellImpl]AntigravityShell.ComEntry::DllCanUnloadNow()
        ret
    }
}

.method public static int32 modopt([mscorlib]System.Runtime.CompilerServices.CallConvStdcall) DllGetClassObject(native int rclsid, native int riid, native int ppv) cil managed
{
    .vtentry 1 : 1
    .export [1] as DllGetClassObject
    .maxstack 3
    call void AntigravityShellShim.Resolver::EnsureInitialized()
    ldarg.0
    ldarg.1
    ldarg.2
    call int32 AntigravityShellShim.Resolver::CallDllGetClassObject(native int, native int, native int)
    ret
}

.method public static int32 modopt([mscorlib]System.Runtime.CompilerServices.CallConvStdcall) DllCanUnloadNow() cil managed
{
    .vtentry 2 : 1
    .export [2] as DllCanUnloadNow
    .maxstack 1
    call void AntigravityShellShim.Resolver::EnsureInitialized()
    call int32 AntigravityShellShim.Resolver::CallDllCanUnloadNow()
    ret
}
