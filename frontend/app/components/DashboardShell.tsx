"use client";

import React from "react";
import { motion } from "framer-motion";
import { fadeInUp } from "./AnimatedContainer";

export default function DashboardShell({
  title,
  subtitle,
  headerAction,
  children,
}: {
  title: string;
  subtitle?: string;
  headerAction?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="w-full">
      <motion.div
        className="mb-6 sm:mb-8 transition-all duration-200"
        variants={fadeInUp}
        initial="hidden"
        animate="visible"
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <h1 className="text-2xl sm:text-3xl font-bold text-gray-900 tracking-tight">
            {title}
          </h1>
          {headerAction ? <div className="shrink-0">{headerAction}</div> : null}
        </div>
        {subtitle ? (
          <p className="mt-1 text-sm sm:text-base text-gray-600 leading-snug">
            {subtitle}
          </p>
        ) : null}
      </motion.div>
      {children}
    </div>
  );
}


