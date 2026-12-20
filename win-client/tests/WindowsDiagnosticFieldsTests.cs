using System.ComponentModel;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsDiagnosticFieldsTests
{
    [Fact]
    public void Win32FailureWritesOnlyNumericCodes()
    {
        // Сбой bootstrap сохраняет HRESULT и native Win32, но не сообщение исключения.
        var error = new Win32Exception(5, "token=secret");

        Assert.Equal(" hresult=0x80004005 win32=5", WindowsDiagnosticFields.Format(error));
    }

    [Fact]
    public void StartupFailureWritesTypeAndHresultWithoutExceptionText()
    {
        // Ошибка запуска без кода Win32 сохраняет тип и HRESULT без секретов или перевода строки.
        var error = new InvalidOperationException("token=secret\nwin32=999");

        Assert.Equal(" type=InvalidOperationException hresult=0x80131509",
            WindowsDiagnosticFields.Format(error, includeType: true));
    }

    [Fact]
    public void OutcomeWithoutExceptionOmitsCodes()
    {
        // Если исключения нет, в исходе не появляются код-заглушка или лишний разделитель.
        Assert.Empty(WindowsDiagnosticFields.Format(null));
    }
}
