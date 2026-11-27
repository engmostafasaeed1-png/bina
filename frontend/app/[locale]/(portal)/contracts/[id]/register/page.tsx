"use client";

import { use } from "react";

import { ContractRegister } from "@/components/notices/ContractRegister";

export default function RegisterPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ContractRegister id={id} />;
}
