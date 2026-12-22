import type { MetricInfoData } from "./components/MetricInfo";

export const GAME_USAGE_INFO: MetricInfoData = {
  description: "Часы запуска известных игр за период.",
  formula:
    "Сумма подтверждённых интервалов работы процесса игры после обрезки границами периода и объединения пересечений; уникальные игроки — клиенты с ненулевым временем игры.",
  source: "Подтверждённые сервером интервалы запуска игр.",
  emptyState: "Нет подтверждённых запусков игр за период.",
};

export const GAME_HOURS_INFO: MetricInfoData = {
  description: "Часы запуска известных игр за период.",
  formula:
    "Сумма подтверждённых интервалов работы процесса игры после обрезки границами периода и объединения пересечений.",
  source: "Подтверждённые сервером интервалы запуска игр.",
  emptyState: "Нет подтверждённых запусков игр за период.",
};

export const GAME_PLAYERS_INFO: MetricInfoData = {
  description: "Уникальные зарегистрированные клиенты, игравшие в игру за период.",
  formula: "Число клиентов с ненулевым временем игры за период.",
  source: "Подтверждённые сервером интервалы запуска игр.",
  emptyState: "Нет подтверждённых запусков игр за период.",
};

export function formatGamePlayedTime(seconds: number): string {
  const roundedHours = Math.round((seconds / 3600) * 10) / 10;
  if (roundedHours > 0) {
    return `${roundedHours.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ч`;
  }
  if (seconds >= 60) {
    return `${Math.round(seconds / 60).toLocaleString("ru-RU")} мин`;
  }
  return `${seconds.toLocaleString("ru-RU")} с`;
}
