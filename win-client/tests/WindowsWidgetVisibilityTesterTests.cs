using System.Reflection;
using Avalonia.Controls;
using Avalonia.Threading;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsWidgetVisibilityTesterTests
{
    [Fact]
    /// <summary>
    /// Проверяет, что в режиме User блокируется SC_MINIMIZE с любыми младшими флагами команды,
    /// а другие системные команды и режимы Locked/Maintenance не блокируются.
    /// </summary>
    public void MinimizeBlockingCoversCommandFlagVariantsAndNonMinimizeCommands()
    {
        const int minimize = WindowsWidgetVisibilityPolicy.ScMinimize;

        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, minimize | 0x0001));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, minimize | 0x000F));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, 0xF01F)); // SC_SIZE after masking
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, 0xF010)); // SC_MOVE
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, 0xF120)); // SC_RESTORE
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.Locked, minimize | 0x0003));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.Maintenance, minimize | 0x0003));
    }

    [Fact]
    /// <summary>
    /// Проверяет границу признака ухода окна за экран: координата ровно -32000 считается
    /// скрытой, а -31999, отрицательная координата левого монитора и нули — допустимыми.
    /// </summary>
    public void OffscreenPositionBoundaryTreatsSentinelAndBelowAsOffscreen()
    {
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(-32000, 100));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(100, -32000));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(-40000, 100));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(-31999, 100));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(100, -31999));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(-1920, 200));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(0, 0));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что в User блокируются уход за экран по любой оси и нулевой или
    /// отрицательный размер окна, а те же параметры в Locked/Maintenance не блокируются.
    /// </summary>
    public void WindowPositionBlockingCoversSingleAxisOffscreenAndNonPositiveSize()
    {
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, 100, 390, 1000));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, -32000, 68, 280));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, 100, 0, 280));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, 100, 68, 0));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, 100, -1, 280));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, 100, 68, -1));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -31999, 100, 68, 280));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, -31999, 390, 1000));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Locked, 100, 100, 0, 0));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Maintenance, 100, 100, -5, -5));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что флаги SWP_NOSIZE и SWP_NOMOVE отключают проверку только своих осей:
    /// восстановление с нулевым размером и перенос без смещения не блокируются, а остальные
    /// некорректные оси и режимы Locked/Maintenance остаются разрешены.
    /// </summary>
    public void WindowPositionBlockingRespectsSwpNoMoveAndSwpNoSizeFlags()
    {
        const int noSize = WindowsWidgetVisibilityPolicy.SwpNoSize;
        const int noMove = WindowsWidgetVisibilityPolicy.SwpNoMove;
        const int noActivate = 0x0010;

        // SWP_NOSIZE: нулевой размер игнорируется, смещение всё ещё проверяется.
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 1852, 340, 0, 0, noSize));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 1852, 340, 0, 0, noSize | noActivate));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, 340, 0, 0, noSize));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 1852, -32000, 0, 0, noSize));

        // SWP_NOMOVE: смещение игнорируется, размер всё ещё проверяется.
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, -32000, 390, 1000, noMove));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, -32000, 68, 280, noMove | noActivate));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, -32000, 0, 280, noMove));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, -32000, 68, 0, noMove));

        // Оба флага заданы: ни смещение, ни размер не проверяются.
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(
            ClientWindowMode.User, -32000, -32000, 0, 0, noMove | noSize));

        // Без флагов обе оси реальны и блокируются только в User.
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, 100, 0, 0, 0));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Locked, -32000, 100, 0, 0, 0));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Maintenance, -32000, -32000, 0, 0, noSize | noMove));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что сохранённая on-screen позиция возвращается как цель переноса,
    /// а неполная или ушедшая за экран позиция заменяется расчётом у правого края.
    /// </summary>
    public void RepositionTargetUsesSavedOnScreenPositionOrRightEdgeFallback()
    {
        Assert.Equal(
            (123, 456),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(123, 456, 0, 0, 1920, 1080, 390, 1000));
        Assert.Equal(
            (-1920, 100),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(-1920, 100, 0, 0, 1920, 1080, 68, 280));
        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(-32000, 456, 0, 0, 1920, 1080, 68, 280));
        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(123, -32000, 0, 0, 1920, 1080, 68, 280));
        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(123, null, 0, 0, 1920, 1080, 68, 280));
        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(null, 456, 0, 0, 1920, 1080, 68, 280));
    }

    [Theory]
    [InlineData(0, 0, 1920, 1080, 68, 280, 1834, 400)]
    [InlineData(0, 0, 1920, 1080, 390, 1000, 1512, 40)]
    [InlineData(-1920, 0, 1920, 1080, 390, 1000, -408, 40)]
    [InlineData(0, 0, 410, 1020, 390, 1000, 18, 18)]
    /// <summary>
    /// Проверяет, что первое восстановление ушедшего за экран виджета без сохранённой
    /// позиции ставит цель внутри рабочей области с учётом его текущего размера,
    /// не меняя размеры, а решение остаётся неактивирующим RepositionNoActivate.
    /// </summary>
    public void FirstOffscreenReconcileTargetFitsWorkAreaWithoutResizing(
        int areaX, int areaY, int areaWidth, int areaHeight,
        int windowWidth, int windowHeight, int expectedX, int expectedY)
    {
        var target = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            null, null, areaX, areaY, areaWidth, areaHeight, windowWidth, windowHeight);

        Assert.Equal((expectedX, expectedY), target);
        Assert.InRange(target.X, areaX, areaX + areaWidth - windowWidth);
        Assert.InRange(target.Y, areaY, areaY + areaHeight - windowHeight);
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(
            ClientWindowMode.User, target.X, target.Y, 0, 0, WindowsWidgetVisibilityPolicy.SwpNoSize | 0x0010));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что на одном экране 1920x1080 окно справа за границей считается
    /// ушедшим за экран, получает решение RepositionNoActivate и цель внутри рабочей
    /// области без изменения размеров окна.
    /// </summary>
    public void SingleScreenOffscreenWindowRepositionsInsideWorkAreaWithoutResize()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];
        var window = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(2500, 100, 2890, 1100);

        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(window, screens));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User,
                visible: true, iconic: false, offscreen: true));

        var target = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            null, null, 0, 0, 1920, 1080, 390, 1000, screens);

        Assert.Equal((1512, 40), target);
        Assert.InRange(target.X, 0, 1920 - 390);
        Assert.InRange(target.Y, 0, 1080 - 1000);
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(
            ClientWindowMode.User, target.X, target.Y, 0, 0, WindowsWidgetVisibilityPolicy.SwpNoSize | 0x0010));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при нескольких экранах, включая монитор с отрицательной
    /// координатой, достаточно пересечения с любым экраном, а окно вне всех экранов
    /// считается ушедшим за экран.
    /// </summary>
    public void MultipleScreensIncludingNegativeOriginUseIntersectionWithAnyScreen()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens =
        [
            new(0, 0, 1920, 1080),
            new(-1920, 0, 0, 1080),
        ];

        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new(-1800, 100, -1410, 1100), screens));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new(100, 100, 490, 1100), screens));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new(-2500, 100, -2110, 1100), screens));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new(2500, 100, 2890, 1100), screens));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new(100, 1500, 490, 2500), screens));
    }

    [Fact]
    /// <summary>
    /// Проверяет граничное поведение пересечения: окно вплотную к краю экрана или
    /// пересекающее край имеет видимую область и не считается ушедшим за экран,
    /// а окно с нулевой площадью пересечения — считается.
    /// </summary>
    public void WindowStraddlingOrFlushWithScreenEdgeIsNotOffscreen()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];

        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(new(0, 0, 390, 1000), screens));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(new(1530, 80, 1920, 1080), screens));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(new(-100, 100, 290, 1100), screens));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(new(1800, 100, 2190, 1100), screens));

        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(new(1920, 100, 2310, 1100), screens));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(new(100, 1080, 490, 2080), screens));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(new(100, 100, 100, 400), screens));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что сохранённая позиция вне всех экранов заменяется целью у правого
    /// края рабочей области, а позиция на дополнительном мониторе сохраняется.
    /// </summary>
    public void SavedPositionOffAllScreensFallsBackWhileSecondaryScreenPositionIsPreserved()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens =
        [
            new(0, 0, 1920, 1080),
            new(-1920, 0, 0, 1080),
        ];

        Assert.Equal(
            (1512, 40),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
                2500, 100, 0, 0, 1920, 1080, 390, 1000, screens));
        Assert.Equal(
            (-1920, 100),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
                -1920, 100, 0, 0, 1920, 1080, 68, 280, screens));
        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
                -2500, 100, 0, 0, 1920, 1080, 68, 280, screens));
    }

    [Fact]
    /// <summary>
    /// Проверяет запасное поведение при пустом списке экранов: признак ухода за экран
    /// определяется по маркеру -32000, а цель переноса считается от рабочей области.
    /// </summary>
    public void EmptyScreenBoundsFallbackUsesSentinelAndWorkAreaTarget()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] empty = [];
        var nonSentinel = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(2500, 100, 2890, 1100);
        var sentinel = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(-32000, 100, -31610, 1100);

        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(nonSentinel, null));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(nonSentinel, empty));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(sentinel, null));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(sentinel, empty));

        Assert.Equal(
            (1834, 400),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
                -32000, 100, 0, 0, 1920, 1080, 68, 280, empty));
        Assert.Equal(
            (2500, 100),
            WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
                2500, 100, 0, 0, 1920, 1080, 390, 1000, empty));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что видимое не свёрнутое окно User с нулевым размером по ширине,
    /// высоте или обеим осям считается ушедшим за экран и получает неактивирующее
    /// решение RepositionNoActivate, а restore-размер берётся из текущих логических
    /// габаритов с масштабом даже при наличии сохранённого размера.
    /// </summary>
    public void VisibleZeroSizeWindowUsesLogicalRestoreSizeWithoutActivation()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] zeroSizeRects =
        [
            new(100, 100, 100, 380),
            new(100, 100, 490, 100),
            new(100, 100, 100, 100),
        ];

        foreach (var rect in zeroSizeRects)
        {
            var offscreen = WindowsWidgetVisibilityPolicy.IsOffscreen(rect, screens);
            Assert.True(offscreen);
            Assert.Equal(
                WindowsWidgetReconcileAction.RepositionNoActivate,
                WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User,
                    visible: true, iconic: false, offscreen: offscreen));
        }

        Assert.Equal((585, 1500), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 280, 390, 1000, 1.5));
        Assert.Equal((585, 1500), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 68, 0, 390, 1000, 1.5));
        Assert.Equal((585, 1500), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, 1.5));
        Assert.Equal((85, 350), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 280, 68, 280, 1.25));
        Assert.Equal((85, 350), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 390, 0, 68, 280, 1.25));
        Assert.Equal((85, 350), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 68, 280, 1.25));
    }

    [Fact]
    /// <summary>
    /// Проверяет сценарий BugHunter: после сворачивания HUD до логических 68x280
    /// при 100% DPI и нулевой геометрии восстанавливается 68x280, несмотря на
    /// сохранённый полный размер 390x1000; полный виджет с устаревшим компактным
    /// размером восстанавливает 390x1000; масштабированные размеры учитывают DPI.
    /// </summary>
    public void ZeroGeometryRestorePrefersCurrentLogicalCompactOrFullStateOverStaleSavedSize()
    {
        Assert.Equal((68, 280),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 68, 280, 1));
        Assert.Equal((390, 1000),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, 1));
        Assert.Equal((85, 350),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 68, 280, 1.25));
        Assert.Equal((585, 1500),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, 1.5));

        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];
        var zeroRect = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(100, 100, 100, 380);
        var offscreen = WindowsWidgetVisibilityPolicy.IsOffscreen(zeroRect, screens);
        Assert.True(offscreen);
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User,
                visible: true, iconic: false, offscreen: offscreen));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что положительный текущий размер предпочтительнее сохранённого
    /// и расчётного, а нормальное положительное окно на экране не требует действий.
    /// </summary>
    public void RestoreSizePrefersPositiveCurrentGeometryAndKeepsOnScreenNoOp()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];
        var normal = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(1512, 40, 1902, 1040);
        var offscreen = WindowsWidgetVisibilityPolicy.IsOffscreen(normal, screens);

        Assert.False(offscreen);
        Assert.Equal(
            WindowsWidgetReconcileAction.None,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User,
                visible: true, iconic: false, offscreen: offscreen));
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 68, 280, 111, 222, 2));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 390, 1000, 111, 222, 2));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(null, null, 390, 1000, 0, 0, 1));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 390, 1000, 0, 0, 0));
    }

    [Theory]
    [InlineData(0, 0, 390, 1000, 1.0, 390, 1000)]
    [InlineData(0, 0, 390, 1000, 1.25, 488, 1250)]
    [InlineData(0, 0, 390, 1000, 1.5, 585, 1500)]
    [InlineData(0, 0, 68, 280, 1.25, 85, 350)]
    [InlineData(0, 0, 68, 280, 1.5, 102, 420)]
    [InlineData(0, 0, 390, 1000, 0, 390, 1000)]
    [InlineData(0, 0, 390, 1000, -2, 390, 1000)]
    [InlineData(0, 0, 390, 1000, double.NaN, 390, 1000)]
    [InlineData(0, 0, 390, 1000, double.PositiveInfinity, 390, 1000)]
    [InlineData(0, 0, 0, -10, 1, 1, 1)]
    [InlineData(0, 0, double.NaN, 280, 1.5, 2, 420)]
    /// <summary>
    /// Проверяет, что при отсутствии сохранённого и текущего размера restore-размер
    /// вычисляется из логических габаритов с учётом масштаба, включая дробный,
    /// а невалидный масштаб или логический размер безопасно заменяются и дают
    /// положительные значения.
    /// </summary>
    public void RestoreSizeUsesLogicalSizeTimesValidScalingAndSafeDefaults(
        int lastWidth, int lastHeight, double logicalWidth, double logicalHeight,
        double scaling, int expectedWidth, int expectedHeight)
    {
        var size = WindowsWidgetVisibilityPolicy.ResolveRestoreSize(
            lastWidth, lastHeight, 0, 0, logicalWidth, logicalHeight, scaling);

        Assert.Equal((expectedWidth, expectedHeight), size);
        Assert.True(size.Width > 0 && size.Height > 0);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при недоступном или невалидном логическом размере либо масштабе
    /// restore-размер берётся из сохранённого валидного размера.
    /// </summary>
    public void RestoreSizeFallsBackToSavedSizeWhenLogicalSizeOrScaleUnavailable()
    {
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, 0));
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, -2));
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, double.NaN));
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, double.PositiveInfinity));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 0, 1000, 1.5));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 390, 0, 1.5));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, double.NaN, 1000, 1.5));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 390, double.NaN, 1.5));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, -1, 1000, 1.5));
    }

    [Fact]
    /// <summary>
    /// Проверяет сценарий BugHunter с недоступным масштабом: при нулевой геометрии
    /// и сохранённом физическом размере 102x420 restore-размер берётся из него
    /// для компактного и полного логического состояния без активации; при известном
    /// масштабе 100% логический компактный размер 68x280 остаётся приоритетнее.
    /// </summary>
    public void UnavailableScaleRestoresSavedPhysicalSizeWithoutActivation()
    {
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screens = [new(0, 0, 1920, 1080)];
        var zeroRect = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(100, 100, 100, 380);
        var offscreen = WindowsWidgetVisibilityPolicy.IsOffscreen(zeroRect, screens);

        Assert.True(offscreen);
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User,
                visible: true, iconic: false, offscreen: offscreen));
        Assert.Equal((102, 420),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 68, 280, double.NaN));
        Assert.Equal((102, 420),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 390, 1000, double.NaN));
        Assert.Equal((68, 280),
            WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 68, 280, 1));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что нулевой, отрицательный или неполный сохранённый размер отклоняется:
    /// при валидном логическом размере используется он, а при недоступном — безопасный
    /// положительный fallback.
    /// </summary>
    public void RestoreSizeRejectsNonPositiveOrIncompleteLastValidSize()
    {
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(0, 280, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(-1, 280, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 0, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, -5, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(null, 1000, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, null, 0, 0, 0, 0, 1));
        Assert.Equal((1, 1), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(-1, -1, 0, 0, 0, 0, 1));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(0, 280, 0, 0, 390, 1000, 1));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, -5, 0, 0, 390, 1000, 1));
    }

    [Fact]
    /// <summary>
    /// Проверяет приоритет решений восстановления виджета в User: свёрнутое окно
    /// восстанавливается без активации, затем показывается скрытое, затем возвращается
    /// смещённое за экран окно; исправное окно не требует действий.
    /// </summary>
    public void ReconcilePrefersRestoreThenShowThenRepositionInUserMode()
    {
        Assert.Equal(
            WindowsWidgetReconcileAction.RestoreNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: false, iconic: true, offscreen: true));
        Assert.Equal(
            WindowsWidgetReconcileAction.RestoreNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: true, offscreen: true));
        Assert.Equal(
            WindowsWidgetReconcileAction.ShowNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: false, iconic: false, offscreen: true));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));
        Assert.Equal(
            WindowsWidgetReconcileAction.None,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: false));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что для Locked и Maintenance любая комбинация видимости,
    /// свёрнутости и смещения за экран не запускает действий восстановления виджета.
    /// </summary>
    public void ReconcileNeverChangesLockedOrMaintenanceForAnyVisibilityState()
    {
        foreach (var mode in new[] { ClientWindowMode.Locked, ClientWindowMode.Maintenance })
        {
            foreach (var visible in new[] { false, true })
            foreach (var iconic in new[] { false, true })
            foreach (var offscreen in new[] { false, true })
            {
                Assert.Equal(
                    WindowsWidgetReconcileAction.None,
                    WindowsWidgetVisibilityPolicy.DecideReconcile(mode, visible, iconic, offscreen));
            }
        }
    }
}

[Collection(nameof(HeadlessUi))]
public sealed class WindowsWidgetClosingTesterTests(HeadlessUi ui)
{
    [Fact]
    /// <summary>
    /// Проверяет, что обычное закрытие окна в режиме User с видимым виджетом
    /// отменяется и не сворачивает виджет в компактный HUD: развёрнутый виджет
    /// остаётся на месте, а анимация сворачивания не запускается.
    /// </summary>
    public Task OrdinaryWindowClosingInUserDoesNotCollapseWidget() => ui.Run(() =>
    {
        var window = new MainWindow();
        var viewModel = (MainViewModel)window.DataContext!;
        var flags = BindingFlags.Instance | BindingFlags.NonPublic;
        var ledger = V2LocalSessionLedger.Create(1, Guid.NewGuid(), Guid.NewGuid(),
            "device-01", null, 0, 0, 147, [], [], guestPaymentId: Guid.NewGuid());
        typeof(MainViewModel).GetMethod("OpenV2Session", flags)!.Invoke(viewModel, [ledger, "Тест"]);
        Dispatcher.UIThread.RunJobs();

        Assert.True(viewModel.IsWidgetContentVisible);
        Assert.False(viewModel.IsAccessLocked);
        Assert.False(viewModel.IsMaintenanceMode);
        Assert.Equal(390, window.Width);
        var expanded = window.FindControl<Grid>("ExpandedWidgetContainer")!;
        var compact = window.FindControl<Button>("CompactWidgetButton")!;
        Assert.True(expanded.IsVisible);
        Assert.False(compact.IsVisible);

        var args = (WindowClosingEventArgs)Activator.CreateInstance(typeof(WindowClosingEventArgs),
            flags, binder: null, args: [WindowCloseReason.WindowClosing, false], culture: null)!;
        typeof(MainWindow).GetMethod("OnClosing", flags)!.Invoke(window, [args]);

        Assert.True(args.Cancel);
        Assert.False((bool)typeof(MainWindow).GetField("_isWidgetCollapsed", flags)!.GetValue(window)!);
        Assert.Null(typeof(MainWindow).GetField("_widgetAnimation", flags)!.GetValue(window));

        using var cancellation = new CancellationTokenSource(TimeSpan.FromMilliseconds(350));
        Dispatcher.UIThread.MainLoop(cancellation.Token);

        Assert.Equal(390, window.Width);
        Assert.True(expanded.IsVisible);
        Assert.False(compact.IsVisible);
        Assert.False((bool)typeof(MainWindow).GetField("_isWidgetCollapsed", flags)!.GetValue(window)!);
    });
}
