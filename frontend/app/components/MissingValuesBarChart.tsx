"use client";

import React, { useMemo } from "react";
import { motion } from "framer-motion";
import { fadeIn } from "./AnimatedContainer";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
} from "recharts";

type MissingValuesDatum = {
  column: string;
  missing: number;
};

export default function MissingValuesBarChart({
  missingValues,
}: {
  missingValues: Record<string, number>;
}) {
  const data: MissingValuesDatum[] = useMemo(
    () =>
      Object.entries(missingValues || {})
        .map(([column, missing]) => ({
          column,
          missing: Number(missing) || 0,
        }))
        .sort(
          (a, b) =>
            b.missing - a.missing || a.column.localeCompare(b.column)
        ),
    [missingValues]
  );

  const hasAny = data.some((datum) => datum.missing > 0);

  if (!data.length || !hasAny) {
    return (
      <div className="flex h-[220px] w-full items-center justify-center rounded-lg border border-gray-200 bg-gray-50 px-4 text-center text-sm text-gray-500">
        No missing values found.
      </div>
    );
  }

  const chartHeight = Math.max(220, Math.min(data.length * 30 + 32, 440));

  return (
    <motion.div
      className="max-h-[440px] w-full overflow-y-auto"
      variants={fadeIn}
      initial="hidden"
      animate="visible"
      aria-label="Missing values by column"
    >
      <ResponsiveContainer width="100%" height={chartHeight}>
        <BarChart
          data={data}
          layout="vertical"
          margin={{ top: 8, right: 16, left: 8, bottom: 8 }}
        >
          <XAxis type="number" allowDecimals={false} />
          <YAxis
            type="category"
            dataKey="column"
            width={128}
            interval={0}
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11 }}
            tickFormatter={(value: string) =>
              value.length > 18 ? `${value.slice(0, 17)}…` : value
            }
          />
          <Tooltip
            formatter={(value: unknown) => [`${value}`, "Missing"]}
            labelFormatter={(label: unknown) => String(label)}
          />
          <Bar dataKey="missing" name="Missing" fill="#111827" barSize={14} />
        </BarChart>
      </ResponsiveContainer>
    </motion.div>
  );
}
