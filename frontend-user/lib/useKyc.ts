"use client";

// KYC form state + submit, shared by the desktop profile (KycForm) and the
// phone APK-port profile (KycRow). Upload PAN + Aadhaar, then submit.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { KycAPI, type KycState } from "@/lib/api";

const PAN_RE = /^[A-Z]{5}[0-9]{4}[A-Z]$/;

export function useKyc() {
  const qc = useQueryClient();
  const { data } = useQuery<KycState>({
    queryKey: ["kyc"],
    queryFn: () => KycAPI.get(),
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  });
  const [pan, setPan] = useState("");
  const [panFile, setPanFile] = useState<File | null>(null);
  const [aadhaarFile, setAadhaarFile] = useState<File | null>(null);
  const [address, setAddress] = useState("");

  const status = data?.status ?? "NONE";
  // Form only when nothing is pending / approved.
  const canSubmit = status === "NONE" || status === "REJECTED" || status === "RESUBMIT";

  const submit = useMutation({
    mutationFn: async () => {
      const [idProof, addrProof] = await Promise.all([KycAPI.upload(panFile!), KycAPI.upload(aadhaarFile!)]);
      return KycAPI.submit({
        id_proof_type: "PAN",
        id_proof_number: pan.trim().toUpperCase(),
        id_proof_url: idProof.url,
        address_proof_type: "AADHAAR",
        address_proof_url: addrProof.url,
        address_text: address.trim(),
      });
    },
    onSuccess: (res) => {
      qc.setQueryData(["kyc"], { ...res, enabled: true });
      setPanFile(null);
      setAadhaarFile(null);
      toast.success("KYC submitted — under review");
    },
    onError: (e: any) => toast.error(e?.message || "Could not submit KYC"),
  });

  function send() {
    const p = pan.trim().toUpperCase();
    if (!PAN_RE.test(p)) return toast.error("Enter a valid PAN number (e.g. ABCDE1234F)");
    if (!panFile) return toast.error("Upload your PAN card");
    if (!aadhaarFile) return toast.error("Upload your Aadhaar card");
    if (address.trim().length < 10) return toast.error("Enter your full address");
    submit.mutate();
  }

  return {
    data,
    enabled: !!data?.enabled,
    status,
    canSubmit,
    pan,
    setPan,
    panFile,
    setPanFile,
    aadhaarFile,
    setAadhaarFile,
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
