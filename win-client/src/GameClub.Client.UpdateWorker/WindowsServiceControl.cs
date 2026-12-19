using System.Runtime.Versioning;
using System.ServiceProcess;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.UpdateWorker;

[SupportedOSPlatform("windows")]
internal sealed class WindowsServiceControl : IServiceControl
{
    private readonly string _serviceName;

    public WindowsServiceControl(string serviceName) => _serviceName = serviceName;

    public Task<ServiceUpdateServiceStatus> GetStatusAsync(CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        using var service = new ServiceController(_serviceName);
        return Task.FromResult(service.Status switch
        {
            ServiceControllerStatus.Stopped => ServiceUpdateServiceStatus.Stopped,
            ServiceControllerStatus.Running => ServiceUpdateServiceStatus.Running,
            ServiceControllerStatus.StartPending => ServiceUpdateServiceStatus.StartPending,
            ServiceControllerStatus.StopPending => ServiceUpdateServiceStatus.StopPending,
            _ => ServiceUpdateServiceStatus.Unknown,
        });
    }

    public Task StopAsync(CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        using var service = new ServiceController(_serviceName);
        if (service.Status is ServiceControllerStatus.Running or ServiceControllerStatus.StartPending
            or ServiceControllerStatus.Paused or ServiceControllerStatus.ContinuePending)
            service.Stop();
        return Task.CompletedTask;
    }

    public Task StartAsync(CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        using var service = new ServiceController(_serviceName);
        if (service.Status == ServiceControllerStatus.Stopped) service.Start();
        return Task.CompletedTask;
    }
}
