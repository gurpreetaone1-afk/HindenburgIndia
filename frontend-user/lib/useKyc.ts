"use client";

// KYC form state + submit, shared by the desktop profile (KycForm) and the
// phone APK-port profile (KycRow). One number (PAN or Aadhaar), one photo of
// that card, optional address.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { KycAPI, type KycState } from "@/lib/api";

const ID_RE = /^([A-Z]{5}[0-9]{4}[A-Z]|[0-9]{12})$/; // PAN or Aadhaar (server runs Verhoeff)

export function useKyc() {
  const qc = useQueryClient();
  const { data } = useQuery<KycState>({
    queryKey: ["kyc"],
    queryFn: () => KycAPI.get(),
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  });
  const [idNumber, setIdNumber] = useState("");
  const [docFile, setDocFile] = useState<File | null>(null);
  const [address, setAddress] = useState("");

  const status = data?.status ?? "NONE";
  // Form only when nothing is pending / approved.
  const canSubmit = status === "NONE" || status === "REJECTED" || status === "RESUBMIT";
  const cleanId = idNumber.replace(/[\s-]/g, "").toUpperCase();

  const submit = useMutation({
    mutationFn: async () => {
      const doc = await KycAPI.upload(docFile!);
      return KycAPI.submit({ id_proof_number: cleanId, id_proof_url: doc.url, address_text: address.trim() });
    },
    onSuccess: (res) => {
      qc.setQueryData(["kyc"], { ...res, enabled: true });
      setDocFile(null);
      toast.success("KYC submitted — under review");
    },
    onError: (e: any) => toast.error(e?.message || "Could not submit KYC"),
  });

  function send() {
    if (!ID_RE.test(cleanId)) return toast.error("Enter a valid PAN (ABCDE1234F) or 12-digit Aadhaar number");
    if (!docFile) return toast.error("Upload a photo of your PAN or Aadhaar card");
    submit.mutate();
  }

  return {
    data,
    enabled: !!data?.enabled,
    status,
    canSubmit,
    idNumber,
    setIdNumber,
    docFile,
    setDocFile,
    address,
    setAddress,
    send,
    busy: submit.isPending,
  };
}

export const KYC_STATUS_LABEL: Record<KycState["status"], string> = {
  NONE: "Not submitted",
  PENDING: "Under review",
  APPROVED: "Verified",
  REJECTED: "Rejected — please resubmit",
  RESUBMIT: "Changes requested — please resubmit",
};
