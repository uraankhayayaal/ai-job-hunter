"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth";
import { Loading } from "@/components/ui";

export default function HomePage() {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (loading) return;
    router.replace(user ? "/lk" : "/login");
  }, [user, loading, router]);

  if (loading) return <Loading text="Проверка сессии…" />;
  return <Loading />;
}
